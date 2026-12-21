import json
import re
import time
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from backend.auth import AdminDatabase

router = APIRouter(prefix='/api/customers', tags=['customers'])
Name = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)]
Version = Annotated[int, Field(strict=True, ge=1)]
CUSTOMER_FIELDS = 'id, name, instagram, buyer_phone, notes, version'
ADDRESS_FIELDS = 'id, recipient_name, recipient_phone, address, version'


def normalize_phone(phone: str | None) -> str | None:
    if not phone:
        return None
    value = re.sub(r'[ .()-]', '', phone)
    if value.startswith('00'):
        value = '+' + value[2:]
    elif re.fullmatch(r'0[0-9]{9,10}', value):
        value = '+84' + value[1:]
    elif value.startswith('84') and len(value) in (11, 12):
        value = '+' + value
    if not re.fullmatch(r'\+?[0-9]{7,15}', value):
        raise ValueError('Số điện thoại không hợp lệ.')
    return value


class CustomerInput(BaseModel):
    name: Name = ''
    instagram: Annotated[str, StringConstraints(strip_whitespace=True, max_length=31)] | None = None
    buyer_phone: Phone | None = None
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ''

    @field_validator('instagram')
    @classmethod
    def normalize_instagram(cls, instagram: str | None) -> str | None:
        if not instagram:
            return None
        username = instagram.removeprefix('@').lower()
        if not re.fullmatch(r'[a-z0-9._]{1,30}', username):
            raise ValueError('Tên tài khoản Instagram không hợp lệ.')
        return username

    @field_validator('buyer_phone')
    @classmethod
    def validate_phone(cls, phone: str | None) -> str | None:
        return normalize_phone(phone)

    @model_validator(mode='after')
    def require_identity(self):
        if not (self.name or self.instagram or self.buyer_phone):
            raise ValueError('Nhập tên, Instagram hoặc số điện thoại người mua.')
        return self


class CustomerUpdate(CustomerInput):
    version: Version


class AddressInput(BaseModel):
    recipient_name: Name = ''
    recipient_phone: Phone | None = None
    address: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]

    @field_validator('recipient_phone')
    @classmethod
    def validate_phone(cls, phone: str | None) -> str | None:
        return normalize_phone(phone)


class AddressUpdate(AddressInput):
    version: Version


def find_customer(conn: Connection, customer_id: int) -> dict:
    row = conn.execute(text(f'SELECT {CUSTOMER_FIELDS} FROM customers WHERE id = :id'),
                       {'id': customer_id}).mappings().one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy khách hàng.')
    return dict(row)


def record_change(conn: Connection, customer_id: int, event: str, snapshot: dict) -> None:
    conn.execute(text('''
        INSERT INTO customer_history (customer_id, event, snapshot, created_at)
        VALUES (:id, :event, :snapshot, :created_at)
    '''), {'id': customer_id, 'event': event, 'snapshot': json.dumps(snapshot, ensure_ascii=False),
           'created_at': int(time.time())})


@router.get('')
def list_customers(engine: AdminDatabase, q: Annotated[str, Query(max_length=200)] = '',
                   offset: Annotated[int, Query(ge=0)] = 0):
    term = q.strip().casefold()
    try:
        phone = normalize_phone(term) or term
    except ValueError:
        phone = term
    with engine.connect() as conn:
        rows = conn.execute(text(f'''
            SELECT {CUSTOMER_FIELDS} FROM customers
            WHERE instr(search_name, :term) > 0 OR instr(COALESCE(instagram, ''), :instagram) > 0
               OR instr(COALESCE(buyer_phone, ''), :phone) > 0
            ORDER BY id DESC LIMIT 51 OFFSET :offset
        '''), {'term': term, 'instagram': term.removeprefix('@') or term, 'phone': phone, 'offset': offset}).mappings().all()
    return {'items': rows[:50], 'has_more': len(rows) > 50}


@router.post('', status_code=201)
def create_customer(payload: CustomerInput, engine: AdminDatabase):
    values = payload.model_dump() | {'search_name': payload.name.casefold()}
    try:
        with engine.begin() as conn:
            cursor = conn.execute(text('''
                INSERT INTO customers (name, search_name, instagram, buyer_phone, notes)
                VALUES (:name, :search_name, :instagram, :buyer_phone, :notes)
            '''), values)
            customer = find_customer(conn, cursor.lastrowid)
            record_change(conn, customer['id'], 'profile_created', customer)
            return customer
    except IntegrityError as error:
        raise HTTPException(status_code=409, detail='Instagram này đã thuộc một hồ sơ khách hàng.') from error


@router.get('/{customer_id}')
def get_customer(customer_id: int, engine: AdminDatabase):
    with engine.connect() as conn:
        customer = find_customer(conn, customer_id)
        addresses = conn.execute(text(f'''
            SELECT {ADDRESS_FIELDS} FROM customer_addresses WHERE customer_id = :id ORDER BY id DESC
        '''), {'id': customer_id}).mappings().all()
        history = conn.execute(text('''
            SELECT id, event, snapshot, created_at FROM customer_history
            WHERE customer_id = :id ORDER BY id DESC
        '''), {'id': customer_id}).mappings().all()
        matches = conn.execute(text('''
            SELECT id, name, instagram FROM customers WHERE buyer_phone = :phone AND id != :id ORDER BY id
        '''), {'phone': customer['buyer_phone'], 'id': customer_id}).mappings().all()
    return {**customer, 'addresses': addresses, 'phone_matches': matches,
            'history': [dict(row) | {'snapshot': json.loads(row['snapshot'])} for row in history]}


@router.put('/{customer_id}')
def update_customer(customer_id: int, payload: CustomerUpdate, engine: AdminDatabase):
    values = payload.model_dump() | {'id': customer_id, 'search_name': payload.name.casefold()}
    try:
        with engine.begin() as conn:
            cursor = conn.execute(text('''
                UPDATE customers SET name = :name, search_name = :search_name, instagram = :instagram,
                    buyer_phone = :buyer_phone, notes = :notes, version = version + 1
                WHERE id = :id AND version = :version
            '''), values)
            customer = find_customer(conn, customer_id)
            if cursor.rowcount != 1:
                raise HTTPException(status_code=409, detail='Hồ sơ đã thay đổi. Hãy tải lại trước khi sửa.')
            record_change(conn, customer_id, 'profile_updated', customer)
            return customer
    except IntegrityError as error:
        raise HTTPException(status_code=409, detail='Instagram này đã thuộc một hồ sơ khách hàng.') from error


@router.post('/{customer_id}/addresses', status_code=201)
def create_address(customer_id: int, payload: AddressInput, engine: AdminDatabase):
    values = payload.model_dump() | {'customer_id': customer_id}
    with engine.begin() as conn:
        find_customer(conn, customer_id)
        cursor = conn.execute(text('''
            INSERT INTO customer_addresses (customer_id, recipient_name, recipient_phone, address)
            VALUES (:customer_id, :recipient_name, :recipient_phone, :address)
        '''), values)
        address = payload.model_dump() | {'id': cursor.lastrowid, 'version': 1}
        record_change(conn, customer_id, 'address_added', address)
        return address


@router.put('/{customer_id}/addresses/{address_id}')
def update_address(customer_id: int, address_id: int, payload: AddressUpdate, engine: AdminDatabase):
    values = payload.model_dump() | {'customer_id': customer_id, 'id': address_id}
    with engine.begin() as conn:
        cursor = conn.execute(text('''
            UPDATE customer_addresses SET recipient_name = :recipient_name, recipient_phone = :recipient_phone,
                address = :address, version = version + 1
            WHERE id = :id AND customer_id = :customer_id AND version = :version
        '''), values)
        if cursor.rowcount != 1:
            exists = conn.execute(text('SELECT 1 FROM customer_addresses WHERE id = :id AND customer_id = :customer_id'),
                                  values).scalar()
            if exists is None:
                raise HTTPException(status_code=404, detail='Không tìm thấy địa chỉ.')
            raise HTTPException(status_code=409, detail='Địa chỉ đã thay đổi. Hãy tải lại trước khi sửa.')
        address = payload.model_dump() | {'id': address_id, 'version': payload.version + 1}
        record_change(conn, customer_id, 'address_updated', address)
        return address
