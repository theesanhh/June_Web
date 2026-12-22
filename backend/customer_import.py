import hashlib
import json
from typing import Annotated, BinaryIO

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, ValidationError, model_validator
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from backend.auth import AuthDatabase, require_admin
from backend.customers import AddressInput, CustomerInput, insert_address, insert_customer
from backend.excel_import_preview import excel_upload
from backend.historical_excel_rows import Column, field_text, read_mapped_rows

router = APIRouter(prefix='/api/import/customers', tags=['import'], dependencies=[Depends(require_admin)])


class CustomerMapping(BaseModel):
    sheet: Annotated[int, Field(strict=True, ge=0, lt=50)]
    first_row: Annotated[int, Field(strict=True, ge=1, le=1000)] = 2
    name: Column | None = None
    instagram: Column | None = None
    buyer_phone: Column | None = None
    notes: Column | None = None
    recipient_name: Column | None = None
    recipient_phone: Column | None = None
    address: Column | None = None

    def columns(self) -> dict[str, int]:
        return self.model_dump(exclude={'sheet', 'first_row'}, exclude_none=True)

    @model_validator(mode='after')
    def require_identity(self):
        if not (self.name or self.instagram or self.buyer_phone):
            raise ValueError('Chọn ít nhất một cột tên, Instagram hoặc số điện thoại người mua.')
        if (self.recipient_name or self.recipient_phone) and not self.address:
            raise ValueError('Chọn cột địa chỉ khi nhập thông tin người nhận.')
        fields_by_column: dict[int, set[str]] = {}
        for key, column in self.columns().items():
            fields_by_column.setdefault(column, set()).add(key)
        for fields in fields_by_column.values():
            if len(fields) > 1 and fields not in ({'name', 'recipient_name'}, {'buyer_phone', 'recipient_phone'}):
                raise ValueError('Kiểm tra cột được chọn cho nhiều trường.')
        return self


def mapping_from_header(value: str) -> CustomerMapping:
    try:
        return CustomerMapping.model_validate_json(value)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=validation_message(error)) from error


def validation_message(error: ValidationError) -> str:
    return error.errors()[0]['msg'].removeprefix('Value error, ')


def phone_cell(value) -> str:
    if type(value) in (int, float):
        if 0 < value < 10**12 and value == int(value):
            digits = str(int(value))
            if digits.startswith('84') and len(digits) in (11, 12):
                return digits
        raise ValueError('Số điện thoại đang lưu dạng số. Chuyển sang ô văn bản và kiểm tra lại số 0 đầu.')
    return field_text(value, 32)


def parse_customer_row(values: dict) -> dict:
    try:
        customer = CustomerInput(name=field_text(values.get('name'), 200), instagram=field_text(values.get('instagram'), 31),
                                 buyer_phone=phone_cell(values.get('buyer_phone')), notes=field_text(values.get('notes'), 4000))
        address = field_text(values.get('address'), 1000)
        recipient = field_text(values.get('recipient_name'), 200)
        recipient_phone = phone_cell(values.get('recipient_phone'))
        if not address and (recipient or recipient_phone):
            raise ValueError('Thiếu địa chỉ cho thông tin người nhận.')
        shipping = AddressInput(address=address, recipient_name=recipient, recipient_phone=recipient_phone) if address else None
    except ValidationError as error:
        raise ValueError(validation_message(error)) from error
    return {'customer': customer.model_dump(), 'shipping': shipping.model_dump() if shipping else None}


def classify(conn: Connection, rows: list[dict]) -> None:
    candidates = [row['customer'] for row in rows]
    keys = {
        'names': json.dumps(list({row['name'].casefold() for row in candidates if row['name']}), ensure_ascii=False),
        'handles': json.dumps(list({row['instagram'] for row in candidates if row['instagram']})),
        'phones': json.dumps(list({row['buyer_phone'] for row in candidates if row['buyer_phone']})),
    }
    existing = conn.execute(text('''
        SELECT search_name, instagram, buyer_phone FROM customers
        WHERE search_name IN (SELECT value FROM json_each(:names))
           OR instagram IN (SELECT value FROM json_each(:handles))
           OR buyer_phone IN (SELECT value FROM json_each(:phones))
    '''), keys).mappings().all()
    handles = {row['instagram'] for row in existing if row['instagram']}
    phones = {row['buyer_phone'] for row in existing if row['buyer_phone']}
    names = {row['search_name'] for row in existing if row['search_name']}
    name_only = {row['search_name'] for row in existing if not (row['instagram'] or row['buyer_phone'])}
    for row in rows:
        customer = row['customer']
        handle, phone, name = customer['instagram'], customer['buyer_phone'], customer['name'].casefold()
        if handle in handles or phone in phones or name in name_only or (not (handle or phone) and name in names):
            row['state'] = 'duplicate'
            continue
        row['state'] = 'ready'
        if handle:
            handles.add(handle)
        if phone:
            phones.add(phone)
        if name:
            names.add(name)
            if not (handle or phone):
                name_only.add(name)


def process_customers(stream: BinaryIO, file_hash: str, mapping: CustomerMapping, engine: Engine, reviewed: str | None = None) -> dict:
    sheet, rows, errors = read_mapped_rows(stream, mapping.sheet, mapping.first_row, mapping.columns(), parse_customer_row)
    if not rows and not errors:
        raise HTTPException(status_code=422, detail='Không có dòng khách hàng trong phần sheet đã chọn.')
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE' if reviewed is not None else 'BEGIN')
        classify(conn, rows)
        ready = [row for row in rows if row['state'] == 'ready']
        review = hashlib.sha256(bytes.fromhex(file_hash))
        review.update(mapping.model_dump_json().encode('utf-8'))
        review.update(json.dumps([row['source_row'] for row in ready]).encode('ascii'))
        fingerprint = review.hexdigest()
        if reviewed is not None:
            if reviewed != fingerprint:
                raise HTTPException(status_code=409, detail='Tệp, ánh xạ hoặc hồ sơ đã thay đổi. Hãy xem trước lại.')
            for row in ready:
                customer = insert_customer(conn, CustomerInput(**row['customer']),
                                           {'source_sheet': sheet, 'source_row': row['source_row']})
                if row['shipping']:
                    insert_address(conn, customer['id'], AddressInput(**row['shipping']))
    return {'sheet': sheet, 'review_hash': fingerprint,
            'counts': {'ready': len(ready), 'duplicate': len(rows) - len(ready), 'invalid': len(errors)},
            'imported': len(ready) if reviewed is not None else 0, 'rows': rows[:40], 'errors': errors[:100]}


@router.post('/preview')
async def preview_customers(request: Request, engine: AuthDatabase, mapping: Annotated[str, Header(alias='X-June-Mapping')]):
    parsed = mapping_from_header(mapping)
    async with excel_upload(request) as (stream, file_hash):
        return await run_in_threadpool(process_customers, stream, file_hash, parsed, engine)


@router.post('/apply')
async def apply_customers(request: Request, engine: AuthDatabase, mapping: Annotated[str, Header(alias='X-June-Mapping')],
                          review_hash: Annotated[str, Header(alias='X-June-Review-Hash')]):
    parsed = mapping_from_header(mapping)
    async with excel_upload(request) as (stream, file_hash):
        return await run_in_threadpool(process_customers, stream, file_hash, parsed, engine, review_hash)
