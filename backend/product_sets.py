from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.auth import AdminDatabase
from backend.catalog import find_product

router = APIRouter(prefix='/api/products/{product_id}/set', tags=['catalog'])
Positive = Annotated[int, Field(strict=True, gt=0)]


class Component(BaseModel):
    product_id: Positive
    variant_id: Positive | None = None
    quantity: Annotated[int, Field(strict=True, ge=1, le=999)]


class SetInput(BaseModel):
    supplier_mode: Literal['whole', 'components']
    freeship_units: Positive
    components: Annotated[list[Component], Field(min_length=1, max_length=100)]
    version: Positive | None = None

    @model_validator(mode='after')
    def validate_components(self):
        total = sum(item.quantity for item in self.components)
        if total < 2 or self.freeship_units > total:
            raise ValueError('Set cần ít nhất 2 món vật lý và số món tính freeship không được vượt số món vật lý.')
        keys = {(item.product_id, item.variant_id) for item in self.components}
        if len(keys) != len(self.components):
            raise ValueError('Hãy nhập tổng số lượng trên một dòng cho mỗi thành phần giống nhau.')
        return self


def load_set(conn: Connection, product_id: int) -> dict | None:
    config = conn.execute(text('''
        SELECT supplier_mode, freeship_units, version FROM product_sets WHERE product_id = :id
    '''), {'id': product_id}).mappings().one_or_none()
    if config is None:
        return None
    components = conn.execute(text('''
        SELECT c.product_id, c.variant_id, c.quantity, p.sku, p.name, v.color, v.size, v.style
        FROM product_set_components c JOIN products p ON p.id = c.product_id
        LEFT JOIN product_variants v ON v.id = c.variant_id
        WHERE c.set_product_id = :id ORDER BY c.position
    '''), {'id': product_id}).mappings().all()
    return dict(config) | {'components': [dict(component) for component in components]}


@router.get('')
def get_set(product_id: int, engine: AdminDatabase):
    with engine.connect() as conn:
        find_product(conn, product_id)
        return load_set(conn, product_id)


@router.put('')
def save_set(product_id: int, payload: SetInput, engine: AdminDatabase):
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        find_product(conn, product_id)
        current = load_set(conn, product_id)
        if payload.version != (current['version'] if current else None):
            raise HTTPException(status_code=409, detail='Set đã thay đổi. Hãy tải lại trước khi sửa.')
        if conn.execute(text('SELECT 1 FROM product_set_components WHERE product_id = :id LIMIT 1'), {'id': product_id}).scalar():
            raise HTTPException(status_code=409, detail='Sản phẩm đang là thành phần của set khác.')

        for component in payload.components:
            if component.product_id == product_id or conn.execute(text('''
                SELECT 1 FROM product_sets WHERE product_id = :id
            '''), {'id': component.product_id}).scalar():
                raise HTTPException(status_code=422, detail='Thành phần phải là sản phẩm riêng lẻ.')
            find_product(conn, component.product_id)
            if component.variant_id is not None and not conn.execute(text('''
                SELECT 1 FROM product_variants WHERE product_id = :product_id AND id = :variant_id
            '''), component.model_dump()).scalar():
                raise HTTPException(status_code=422, detail='Biến thể không thuộc sản phẩm thành phần đã chọn.')

        config = {'id': product_id, 'supplier_mode': payload.supplier_mode, 'freeship_units': payload.freeship_units}
        conn.execute(text('''
            INSERT INTO product_sets (product_id, supplier_mode, freeship_units) VALUES (:id, :supplier_mode, :freeship_units)
            ON CONFLICT(product_id) DO UPDATE SET supplier_mode = excluded.supplier_mode,
                freeship_units = excluded.freeship_units, version = product_sets.version + 1
        '''), config)
        conn.execute(text('DELETE FROM product_set_components WHERE set_product_id = :id'), config)
        conn.execute(text('''
            INSERT INTO product_set_components (set_product_id, position, product_id, variant_id, quantity)
            VALUES (:set_product_id, :position, :product_id, :variant_id, :quantity)
        '''), [component.model_dump() | {'set_product_id': product_id, 'position': pos}
               for pos, component in enumerate(payload.components)])
        return load_set(conn, product_id)
