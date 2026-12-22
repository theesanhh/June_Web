import hashlib
from contextlib import asynccontextmanager, closing
from datetime import date, datetime, time
from math import isfinite
from tempfile import TemporaryFile
from typing import BinaryIO
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from defusedxml.common import DefusedXmlException
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from backend.auth import require_admin

router = APIRouter(prefix='/api/import', tags=['import'], dependencies=[Depends(require_admin)])
MAX_FILE_BYTES = 500 * 1024 * 1024
MAX_EXPANDED_BYTES = 1024 * 1024 * 1024
MAX_METADATA_BYTES = 64 * 1024 * 1024
MAX_ZIP_ENTRIES = 20_000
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


def check_excel_package(stream: BinaryIO) -> int:
    stream.seek(0)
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
        metadata_size = sum(entry.file_size for entry in entries
                            if not entry.filename.startswith(('xl/worksheets/', 'xl/media/')))
        if metadata_size > MAX_METADATA_BYTES:
            raise HTTPException(status_code=413, detail='Phần dữ liệu Excel phải nạp vào bộ nhớ quá lớn. Hãy chia tệp rồi thử lại.')
        media_count = sum(name.startswith('xl/media/') and not name.endswith('/') for name in names)
    stream.seek(0)
    return media_count


def inspect_workbook(stream: BinaryIO) -> dict:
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


@asynccontextmanager
async def excel_upload(request: Request):
    detail = 'Dung lượng file Excel tối đa 500 MB.'
    content_length = request.headers.get('content-length')
    if content_length and content_length.isdecimal() and int(content_length) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=detail)
    size = 0
    digest = hashlib.sha256()
    try:
        with TemporaryFile() as stream:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_FILE_BYTES:
                    raise HTTPException(status_code=413, detail=detail)
                if chunk:
                    digest.update(chunk)
                    await run_in_threadpool(stream.write, chunk)
            await run_in_threadpool(stream.flush)
            yield stream, digest.hexdigest()
    except OSError as error:
        raise HTTPException(status_code=507, detail='Không thể lưu file Excel tạm. Kiểm tra dung lượng ổ đĩa rồi thử lại.') from error


@router.post('/preview')
async def preview_import(request: Request):
    async with excel_upload(request) as (stream, _):
        return await run_in_threadpool(inspect_workbook, stream)
