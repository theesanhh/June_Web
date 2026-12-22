import re
from collections.abc import Callable
from contextlib import closing
from datetime import date, datetime
from io import BytesIO
from typing import Annotated, Literal
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from defusedxml.common import DefusedXmlException
from fastapi import HTTPException
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, Field, model_validator

from backend.excel_import_preview import check_excel_package
from backend.settings import MAX_VND

Column = Annotated[int, Field(strict=True, ge=1, le=50)]
MAX_HISTORY_ROWS = 5000
OPTIONAL_TEXT = {'customer_name': 200, 'instagram': 200, 'sku': 64, 'source_status': 200,
                 'address': 1000, 'recipient_phone': 64, 'notes': 4000}


class HistoryMapping(BaseModel):
    sheet: Annotated[int, Field(strict=True, ge=0, lt=50)]
    first_row: Annotated[int, Field(strict=True, ge=1, le=1000)] = 2
    product_name: Column
    unit_price: Column
    quantity: Column | None = None
    date: Column | None = None
    deposit: Column | None = None
    customer_name: Column | None = None
    instagram: Column | None = None
    sku: Column | None = None
    address: Column | None = None
    recipient_phone: Column | None = None
    source_status: Column | None = None
    notes: Column | None = None
    sale_class: Literal['normal', 'sale'] | None = None

    @model_validator(mode='after')
    def distinct_columns(self):
        columns = self.columns().values()
        if len(columns) != len(set(columns)):
            raise ValueError('Mỗi cột chỉ được ánh xạ cho một trường.')
        return self

    def columns(self) -> dict[str, int]:
        return self.model_dump(exclude={'sheet', 'first_row', 'sale_class'}, exclude_none=True)


def field_text(value, limit: int) -> str:
    if value is None:
        return ''
    result = str(value).strip()
    if len(result) > limit:
        raise ValueError('Có trường văn bản dài hơn giới hạn lưu.')
    return result


def amount(value, label: str, *, minimum: int = 0, maximum: int = MAX_VND) -> int:
    if type(value) in {float, int} and str(value) not in {'nan', 'inf', '-inf'} and value == int(value):
        result = int(value)
    elif isinstance(value, str):
        compact = value.strip()
        if len(compact) > 30 or not re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+|[0-9]{1,3}(?:,[0-9]{3})+)', compact):
            raise ValueError(f'{label} cần là số nguyên.')
        result = int(compact.replace('.', '').replace(',', ''))
    else:
        raise ValueError(f'{label} cần là số nguyên.')
    if not minimum <= result <= maximum:
        raise ValueError(f'{label} vượt phạm vi được hỗ trợ.')
    return result


def source_date(value) -> str | None:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        for pattern in ('%Y-%m-%d', '%d/%m/%Y'):
            try:
                return datetime.strptime(value.strip(), pattern).date().isoformat()
            except ValueError:
                continue
    raise ValueError('Ngày chốt cần là ngày Excel, DD/MM/YYYY hoặc YYYY-MM-DD.')


def parse_row(values: dict, mapping: HistoryMapping) -> dict:
    product = field_text(values['product_name'], 200)
    if not product:
        raise ValueError('Thiếu tên sản phẩm.')
    price = amount(values['unit_price'], 'Đơn giá')
    quantity = amount(values.get('quantity'), 'Số lượng', minimum=1, maximum=999) if mapping.quantity else 1
    if quantity * price > MAX_VND:
        raise ValueError('Tiền hàng vượt giới hạn lưu.')
    deposit = values.get('deposit')
    return {key: field_text(values.get(key), limit) for key, limit in OPTIONAL_TEXT.items()} | {
        'product_name': product, 'unit_price': price, 'quantity': quantity, 'ordered_on': source_date(values.get('date')),
        'deposit': None if deposit in (None, '') else amount(deposit, 'Tiền cọc'), 'sale_class': mapping.sale_class,
    }


def read_history(content: bytes, mapping: HistoryMapping) -> tuple[str, list[dict], list[dict]]:
    return read_mapped_rows(content, mapping.sheet, mapping.first_row, mapping.columns(),
                            lambda values: parse_row(values, mapping))


def read_mapped_rows(content: bytes, sheet_index: int, first_row: int, columns: dict[str, int],
                     parse: Callable[[dict], dict]) -> tuple[str, list[dict], list[dict]]:
    stream = BytesIO(content)
    rows, issues = [], []
    try:
        check_excel_package(stream)
        with closing(load_workbook(stream, read_only=True, data_only=False, keep_links=False)) as workbook:
            if sheet_index >= len(workbook.worksheets):
                raise HTTPException(status_code=422, detail='Không tìm thấy sheet đã chọn.')
            sheet = workbook.worksheets[sheet_index]
            end = first_row + MAX_HISTORY_ROWS - 1
            if sheet.max_row and sheet.max_row > end:
                raise HTTPException(status_code=413, detail='Mỗi lượt xem trước tối đa 5.000 dòng. Chia sheet nếu cần.')
            grid = sheet.iter_rows(min_row=first_row, max_row=end + 1, max_col=max(columns.values()))
            for index, row in enumerate(grid, start=first_row):
                cells = {key: row[column - 1] for key, column in columns.items()}
                values = {key: cell.value for key, cell in cells.items()}
                if all(value in (None, '') for value in values.values()):
                    continue
                if index > end:
                    raise HTTPException(status_code=413, detail='Sheet vượt 5.000 dòng dữ liệu.')
                try:
                    if any(cell.data_type == 'f' for cell in cells.values()):
                        raise ValueError('Cột đã ánh xạ chứa công thức. Hãy chuyển ô thành giá trị trước.')
                    rows.append({'source_row': index} | parse(values))
                except ValueError as error:
                    issues.append({'row': index, 'message': str(error)})
            return sheet.title, rows, issues
    except (BadZipFile, InvalidFileException, ParseError, DefusedXmlException, KeyError, OSError) as error:
        raise HTTPException(status_code=422, detail='Không thể đọc sheet Excel lịch sử.') from error
