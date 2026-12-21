import json
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from backend.auth import AdminDatabase
from backend.catalog import Amount, find_product

router = APIRouter(prefix='/api/products/{product_id}/variants', tags=['catalog'])
Attribute = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
FIELDS = 'id, product_id, color, size, style, sale_price, active, version'


class VariantInput(BaseModel):
    color: Attribute = ''
    size: Attribute = ''
    style: Attribute = ''
    sale_price: Amount | None = None
    active: bool = True

    @model_validator(mode='after')
    def require_attribute(self):
        if not (self.color or self.size or self.style):
            raise ValueError('Nhập ít nhất một thuộc tính cho biến thể.')
        return self

    def database_values(self) -> dict:
        attributes = [value.casefold() for value in (self.color, self.size, self.style)]
        return self.model_dump() | {'attribute_key': json.dumps(attributes, ensure_ascii=False)}


class VariantUpdate(VariantInput):
    version: Annotated[int, Field(strict=True, ge=1)]


def variant_view(row, product_price: int) -> dict:
    variant = dict(row)
    variant['active'] = bool(variant['active'])
    variant['effective_price'] = product_price if variant['sale_price'] is None else variant['sale_price']
    return variant


def find_variant(conn: Connection, product_id: int, variant_id: int, product_price: int) -> dict:
    variant = conn.execute(text(f'''
        SELECT {FIELDS} FROM product_variants WHERE id = :variant_id AND product_id = :product_id
    '''), {'variant_id': variant_id, 'product_id': product_id}).mappings().one_or_none()
    if variant is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy biến thể của sản phẩm này.')
    return variant_view(variant, product_price)


@router.get('')
def list_variants(product_id: int, engine: AdminDatabase):
    with engine.connect() as conn:
        product = find_product(conn, product_id)
        rows = conn.execute(text(f'SELECT {FIELDS} FROM product_variants WHERE product_id = :id ORDER BY id'),
                            {'id': product_id}).mappings().all()
    return [variant_view(row, product['sale_price']) for row in rows]


@router.post('', status_code=201)
def create_variant(product_id: int, payload: VariantInput, engine: AdminDatabase):
    try:
        with engine.begin() as conn:
            product = find_product(conn, product_id)
            result = conn.execute(text('''
                INSERT INTO product_variants (product_id, color, size, style, attribute_key, sale_price, active)
                VALUES (:product_id, :color, :size, :style, :attribute_key, :sale_price, :active)
            '''), payload.database_values() | {'product_id': product_id})
            return find_variant(conn, product_id, result.lastrowid, product['sale_price'])
    except IntegrityError as error:
        raise HTTPException(status_code=409, detail='Sản phẩm đã có biến thể với cùng thuộc tính.') from error


@router.put('/{variant_id}')
def update_variant(product_id: int, variant_id: int, payload: VariantUpdate, engine: AdminDatabase):
    try:
        with engine.begin() as conn:
            product = find_product(conn, product_id)
            result = conn.execute(text('''
                UPDATE product_variants SET color = :color, size = :size, style = :style, attribute_key = :attribute_key,
                    sale_price = :sale_price, active = :active, version = version + 1
                WHERE id = :variant_id AND product_id = :product_id AND version = :version
            '''), payload.database_values() | {'product_id': product_id, 'variant_id': variant_id})
            saved = find_variant(conn, product_id, variant_id, product['sale_price'])
            if result.rowcount != 1:
                raise HTTPException(status_code=409, detail='Biến thể đã thay đổi. Hãy tải lại trước khi sửa.')
            return saved
    except IntegrityError as error:
        raise HTTPException(status_code=409, detail='Sản phẩm đã có biến thể với cùng thuộc tính.') from error
