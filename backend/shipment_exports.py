import json
import time
from io import BytesIO
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from pydantic import BaseModel, Field
from sqlalchemy import text

from backend.auth import AuthDatabase, NO_CACHE, require_admin
from backend.excel_reports import add_sheet
from backend.orders import Reference

router = APIRouter(prefix='/api/reports', tags=['reports'], dependencies=[Depends(require_admin)])


class Selection(BaseModel):
    request_id: UUID
    shipment_ids: Annotated[list[Reference], Field(min_length=1, max_length=500)]
    confirm_reexport: bool = False


@router.post('/shipments.xlsx')
def export_shipments(payload: Selection, engine: AuthDatabase):
    ids = sorted(set(payload.shipment_ids))
    if len(ids) != len(payload.shipment_ids):
        raise HTTPException(status_code=422, detail='Chỉ chọn mỗi lần giao một lần.')
    encoded_ids = json.dumps(ids)
    key = str(payload.request_id)
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        previous = conn.execute(text('SELECT id, selected_ids FROM shipment_exports WHERE request_id = :key'),
                                {'key': key}).mappings().one_or_none()
        if previous and previous['selected_ids'] != encoded_ids:
            raise HTTPException(status_code=409, detail='Mã yêu cầu đã dùng cho danh sách lần giao khác.')
        already_exported = conn.execute(text('''
            SELECT DISTINCT shipment_id FROM shipment_export_rows WHERE shipment_id IN (SELECT value FROM json_each(:ids))
            ORDER BY shipment_id
        '''), {'ids': encoded_ids}).scalars().all()
        if already_exported and not (payload.confirm_reexport or previous):
            raise HTTPException(status_code=409, detail={'code': 'reexport_required', 'shipment_ids': already_exported,
                                                        'message': 'Một số lần giao đã từng xuất Excel.'})
        rows = conn.execute(text('''
            SELECT id, recipient_name, recipient_phone, address, json_extract(amounts, '$.cod') AS cod,
                   carrier, tracking_code, packed_at, service_pending FROM shipments
            WHERE id IN (SELECT value FROM json_each(:ids)) ORDER BY id
        '''), {'ids': encoded_ids}).mappings().all()
        if len(rows) != len(ids):
            raise HTTPException(status_code=404, detail='Có lần giao đã chọn không tồn tại.')
        if any(not row['packed_at'] or row['service_pending'] or not all(row[field] for field in (
            'recipient_name', 'recipient_phone', 'address',
        )) for row in rows):
            raise HTTPException(status_code=409, detail='Chỉ xuất lần giao đã đóng gói, đủ thông tin và hoàn thành dịch vụ ngoài.')

        book = Workbook(write_only=True)
        buffer = BytesIO()
        add_sheet(book, 'Lần giao nội bộ', ('Mã lần giao', 'Người nhận', 'Điện thoại', 'Địa chỉ', 'COD (VND)', 'Hãng', 'Mã vận đơn'),
                  ((row['id'], row['recipient_name'], row['recipient_phone'], row['address'], row['cod'],
                    row['carrier'], row['tracking_code']) for row in rows))
        book.save(buffer)
        buffer.seek(0)
        if not previous:
            result = conn.execute(text('''
                INSERT INTO shipment_exports (request_id, selected_ids, exported_at) VALUES (:key, :ids, :time)
            '''), {'key': key, 'ids': encoded_ids, 'time': int(time.time())})
            conn.execute(text('INSERT INTO shipment_export_rows (export_id, shipment_id) VALUES (:export, :shipment)'),
                         [{'export': result.lastrowid, 'shipment': item} for item in ids])

    return StreamingResponse(iter(lambda: buffer.read(65536), b''),
                             media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                             headers=NO_CACHE | {'Content-Disposition': 'attachment; filename="june-lan-giao-noi-bo.xlsx"'})
