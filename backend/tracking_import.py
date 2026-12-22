import hashlib
from collections import Counter
from contextlib import closing
from io import BytesIO
from typing import Annotated
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from defusedxml.common import DefusedXmlException
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from backend.auth import AuthDatabase, require_admin
from backend.excel_import_preview import check_excel_package, excel_body
from backend.transport import Handover

router = APIRouter(prefix='/api/import/tracking', tags=['transport'], dependencies=[Depends(require_admin)])
TAB = 'Lần giao nội bộ'
REQUIRED = ('Mã lần giao', 'Hãng', 'Mã vận đơn')
ROW_LIMIT = 500


def read_rows(content: bytes) -> list[dict]:
    stream = BytesIO(content)
    rows = []
    try:
        check_excel_package(stream)
        with closing(load_workbook(stream, read_only=True, data_only=False, keep_links=False)) as workbook:
            if TAB not in workbook.sheetnames:
                raise HTTPException(status_code=422, detail='Chọn file Excel nội bộ đã xuất từ màn hình Soạn hàng.')
            sheet = workbook[TAB]
            if sheet.max_row and sheet.max_row > ROW_LIMIT + 1:
                raise HTTPException(status_code=422, detail='Mỗi tệp nhập tối đa 500 lần giao.')
            grid = iter(sheet.iter_rows(max_row=ROW_LIMIT + 2, max_col=30))
            labels = [str(cell.value or '').strip() for cell in next(grid, [])]
            if any(labels.count(header) != 1 for header in REQUIRED):
                raise HTTPException(status_code=422, detail='Giữ đúng các cột Mã lần giao, Hãng và Mã vận đơn từ bản xuất.')
            positions = [labels.index(header) for header in REQUIRED]
            for index, cells in enumerate(grid, start=2):
                code, carrier, tracking = (cells[position] for position in positions)
                if carrier.value in (None, '') and tracking.value in (None, ''):
                    continue
                if index > ROW_LIMIT + 1:
                    raise HTTPException(status_code=422, detail='Mỗi tệp nhập tối đa 500 lần giao.')
                raw = code.value
                shipment_id = int(raw) if isinstance(raw, str) and raw.isascii() and raw.isdecimal() and len(raw) <= 16 else raw
                row = {'row': index, 'shipment_id': None, 'carrier': None, 'tracking_code': None, 'state': 'error'}
                if (type(shipment_id) is not int or not 0 < shipment_id <= 9_007_199_254_740_991
                        or any(cell.data_type == 'f' for cell in (code, carrier, tracking))):
                    rows.append(row | {'message': 'Mã lần giao phải là số nguyên và các cột nhập phải là giá trị tĩnh.'})
                    continue
                row['shipment_id'] = shipment_id
                try:
                    payload = Handover(carrier=carrier.value, tracking_code=tracking.value)
                    rows.append(row | payload.model_dump() | {'state': 'candidate', 'message': ''})
                except ValidationError:
                    rows.append(row | {'message': 'Điền hãng và mã vận đơn dạng văn bản để giữ số 0 ở đầu.'})
    except (BadZipFile, InvalidFileException, ParseError, DefusedXmlException, KeyError, ValueError, OSError) as error:
        raise HTTPException(status_code=422, detail='Không thể đọc file mã vận đơn.') from error
    if not rows:
        raise HTTPException(status_code=422, detail='Chưa có dòng nào đã điền hãng và mã vận đơn.')
    return rows


def validate_rows(conn: Connection, rows: list[dict]) -> list[dict]:
    id_counts = Counter(row['shipment_id'] for row in rows if row['shipment_id'] is not None)
    tracking_counts = Counter((row['carrier'].casefold(), row['tracking_code'].casefold())
                              for row in rows if row['state'] == 'candidate')
    for row in rows:
        if row['state'] != 'candidate':
            continue
        tracking = (row['carrier'].casefold(), row['tracking_code'].casefold())
        if id_counts[row['shipment_id']] > 1 or tracking_counts[tracking] > 1:
            row.update(state='error', message='Mã lần giao hoặc mã vận đơn bị lặp trong tệp.')
            continue
        saved = conn.execute(text('SELECT status, carrier, tracking_code, service_pending FROM shipments WHERE id = :shipment_id'),
                             row).mappings().one_or_none()
        if saved is None:
            row.update(state='error', message='Không tìm thấy lần giao.')
        elif saved['tracking_code'] and (saved['carrier'].casefold(), saved['tracking_code'].casefold()) == tracking:
            row.update(state='same', message='Mã vận đơn đã được lưu.')
        elif saved['tracking_code']:
            row.update(state='error', message='Lần giao đã có mã khác. Kiểm tra file trước khi tiếp tục.')
        elif saved['status'] != 'packed' or saved['service_pending']:
            row.update(state='error', message='Lần giao cần đóng gói và hoàn thành dịch vụ ngoài.')
        elif conn.execute(text('''
            SELECT 1 FROM shipments WHERE lower(carrier) = lower(:carrier) AND lower(tracking_code) = lower(:tracking_code)
        '''), row).scalar():
            row.update(state='error', message='Mã vận đơn đã thuộc một lần giao khác.')
        else:
            row.update(state='ready', message='Có thể lưu mã vận đơn.')
    return rows


def process_tracking(content: bytes, engine: Engine, apply: bool = False) -> dict:
    rows = read_rows(content)
    fingerprint = hashlib.sha256(content).hexdigest()
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE' if apply else 'BEGIN')
        validate_rows(conn, rows)
        errors = sum(row['state'] == 'error' for row in rows)
        ready = [row for row in rows if row['state'] == 'ready']
        if apply and errors:
            raise HTTPException(status_code=409, detail='Có dòng không còn hợp lệ. Hãy xem trước lại để kiểm tra từng dòng.')
        if apply and ready:
            conn.execute(text('''
                UPDATE shipments SET carrier = :carrier, tracking_code = :tracking_code WHERE id = :shipment_id
            '''), ready)
        return {'file_hash': fingerprint, 'rows': rows, 'ready': len(ready), 'errors': errors, 'updated': len(ready) if apply else 0}


@router.post('/preview')
async def preview_tracking(request: Request, engine: AuthDatabase):
    return await run_in_threadpool(process_tracking, await excel_body(request), engine)


@router.post('/apply')
async def apply_tracking(request: Request, engine: AuthDatabase, file_hash: Annotated[str, Header(alias='X-June-File-Hash')]):
    content = await excel_body(request)
    if hashlib.sha256(content).hexdigest() != file_hash:
        raise HTTPException(status_code=409, detail='Tệp đã thay đổi. Hãy xem trước lại trước khi lưu mã.')
    return await run_in_threadpool(process_tracking, content, engine, True)
