import re
import time
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, HttpUrl, StringConstraints, field_validator
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from backend.auth import AdminDatabase
from backend.settings import MAX_VND

router = APIRouter(prefix='/api/products', tags=['catalog'])
Amount = Annotated[int, Field(strict=True, ge=0, le=MAX_VND)]
FIELDS = 'id, sku, name, category, sale_price, purchase_estimate, shipping_estimate, source_url, notes, active, version'


class ProductInput(BaseModel):
    sku: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    category: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ''
    sale_price: Amount
    purchase_estimate: Amount | None = None
    shipping_estimate: Amount | None = None
    source_url: HttpUrl | None = None
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ''
    active: bool = True

    @field_validator('sku')
    @classmethod
    def normalize_sku(cls, sku: str) -> str:
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', sku):
            raise ValueError('SKU chỉ dùng chữ Latin, số, dấu chấm, gạch ngang hoặc gạch dưới.')
        return sku.upper()

    def database_values(self) -> dict:
        return self.model_dump(mode='json') | {'search_name': self.name.casefold()}


class ProductUpdate(ProductInput):
    version: Annotated[int, Field(strict=True, ge=1)]


def product_view(row) -> dict:
    product = dict(row)
    product['active'] = bool(product['active'])
    purchase = product['purchase_estimate']
    shipping = product['shipping_estimate']
    product['estimated_profit'] = product['sale_price'] - purchase - shipping if purchase is not None and shipping is not None else None
    return product


def find_product(conn: Connection, product_id: int) -> dict:
    row = conn.execute(text(f'SELECT {FIELDS} FROM products WHERE id = :id'),
                       {'id': product_id}).mappings().one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy sản phẩm.')
    return product_view(row)


def record_price(conn: Connection, product: dict) -> None:
    conn.execute(text('''
        INSERT INTO product_price_history (product_id, sale_price, created_at) VALUES (:id, :sale_price, :time)
    '''), {'id': product['id'], 'sale_price': product['sale_price'], 'time': int(time.time())})


@router.get('')
def list_products(engine: AdminDatabase, q: Annotated[str, Query(max_length=200)] = '',
                  state: Literal['all', 'active', 'inactive'] = 'all',
                  offset: Annotated[int, Query(ge=0)] = 0):
    term = q.strip()
    with engine.connect() as conn:
        rows = conn.execute(text(f'''
            SELECT {FIELDS} FROM products
            WHERE (:active IS NULL OR active = :active) AND (
                instr(search_name, :term) > 0 OR instr(sku, :sku) > 0
            ) ORDER BY id DESC LIMIT 51 OFFSET :offset
        '''), {'active': None if state == 'all' else int(state == 'active'), 'term': term.casefold(),
               'sku': term.upper(), 'offset': offset}).mappings().all()
    return {'items': [product_view(row) for row in rows[:50]], 'has_more': len(rows) > 50}


@router.post('', status_code=201)
def create_product(payload: ProductInput, engine: AdminDatabase):
    try:
        with engine.begin() as conn:
            result = conn.execute(text('''
                INSERT INTO products (sku, name, search_name, category, sale_price, purchase_estimate,
                                      shipping_estimate, source_url, notes, active)
                VALUES (:sku, :name, :search_name, :category, :sale_price, :purchase_estimate,
                        :shipping_estimate, :source_url, :notes, :active)
            '''), payload.database_values())
            product = find_product(conn, result.lastrowid)
            record_price(conn, product)
            return product
    except IntegrityError as error:
        raise HTTPException(status_code=409, detail='SKU đã có trong catalog.') from error


@router.get('/{product_id}')
def get_product(product_id: int, engine: AdminDatabase):
    with engine.connect() as conn:
        product = find_product(conn, product_id)
        history = conn.execute(text('''
            SELECT id, sale_price, created_at FROM product_price_history WHERE product_id = :id ORDER BY id DESC
        '''), {'id': product_id}).mappings().all()
    return product | {'price_history': history}


@router.put('/{product_id}')
def update_product(product_id: int, payload: ProductUpdate, engine: AdminDatabase):
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql('BEGIN IMMEDIATE')
            old = find_product(conn, product_id)
            if old['version'] != payload.version:
                raise HTTPException(status_code=409, detail='Sản phẩm đã thay đổi. Hãy tải lại trước khi sửa.')
            conn.execute(text('''
                UPDATE products SET sku = :sku, name = :name, search_name = :search_name, category = :category,
                    sale_price = :sale_price, purchase_estimate = :purchase_estimate, shipping_estimate = :shipping_estimate,
                    source_url = :source_url, notes = :notes, active = :active, version = version + 1
                WHERE id = :id
            '''), payload.database_values() | {'id': product_id})
            saved = find_product(conn, product_id)
            if saved['sale_price'] != old['sale_price']:
                record_price(conn, saved)
            return saved
    except IntegrityError as error:
        raise HTTPException(status_code=409, detail='SKU đã có trong catalog.') from error
