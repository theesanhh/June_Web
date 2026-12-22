from contextlib import closing
from datetime import date, datetime, time
from io import BytesIO
from math import isfinite
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from defusedxml.common import DefusedXmlException
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from backend.auth import require_admin

router = APIRouter(prefix='/api/import', tags=['import'], dependencies=[Depends(require_admin)])
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_EXPANDED_BYTES = 128 * 1024 * 1024
MAX_ZIP_ENTRIES = 4096
PREVIEW_ROWS = 15
PREVIEW_COLUMNS = 15


def preview_cell(cell) -> str | int | float | bool | None:
    if cell.data_type == 'f':
        return '[Công thức]'
    value = cell.value
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, str):
        return value[:240]
    if isinstance(value, float) and not isfinite(value):
        return None
    return value


def check_excel_package(stream: BytesIO) -> int:
    with ZipFile(stream) as package:
        entries = package.infolist()
        if len(entries) > MAX_ZIP_ENTRIES or sum(entry.file_size for entry in entries) > MAX_EXPANDED_BYTES:
            raise HTTPException(status_code=413, detail='File Excel quá lớn sau khi giải nén.')
        if any(entry.flag_bits & 1 for entry in entries):
            raise HTTPException(status_code=422, detail='Chọn bản Excel có thể mở trực tiếp để xem trước.')
        names = {entry.filename for entry in entries}
        if len(names) != len(entries) or '[Content_Types].xml' not in names or 'xl/workbook.xml' not in names:
            raise HTTPException(status_code=422, detail='Chọn file .xlsx hợp lệ.')
        if any(name.casefold().endswith('/vbaproject.bin') for name in names):
            raise HTTPException(status_code=422, detail='Chọn bản .xlsx chưa chứa macro.')
        media_count = sum(name.startswith('xl/media/') and not name.endswith('/') for name in names)
    stream.seek(0)
    return media_count


def inspect_workbook(content: bytes) -> dict:
    stream = BytesIO(content)
    try:
        media_count = check_excel_package(stream)
        with closing(load_workbook(stream, read_only=True, data_only=False, keep_links=False)) as workbook:
            sheets = []
            for sheet in workbook.worksheets[:50]:
                preview = [[preview_cell(cell) for cell in row] for row in sheet.iter_rows(
                    max_row=min(sheet.max_row or PREVIEW_ROWS, PREVIEW_ROWS),
                    max_col=min(sheet.max_column or PREVIEW_COLUMNS, PREVIEW_COLUMNS),
                )]
                sheets.append({'name': sheet.title, 'rows_declared': sheet.max_row, 'columns_declared': sheet.max_column,
                               'preview': preview, 'hidden': sheet.sheet_state != 'visible'})
            return {'sheet_count': len(workbook.worksheets), 'sheets': sheets, 'embedded_media_count': media_count}
    except (BadZipFile, InvalidFileException, ParseError, DefusedXmlException, KeyError, ValueError, OSError) as error:
        raise HTTPException(status_code=422, detail='Không thể đọc file .xlsx này.') from error


async def excel_body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_FILE_BYTES:
            raise HTTPException(status_code=413, detail='File Excel phải dưới 16 MB.')
        data.extend(chunk)
    return bytes(data)


@router.post('/preview')
async def preview_import(request: Request):
    return await run_in_threadpool(inspect_workbook, await excel_body(request))
