import json
import time
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.auth import AdminDatabase
from backend.catalog import Amount, find_product
from backend.customers import find_customer
from backend.product_sets import load_set
from backend.settings import MAX_VND
from backend.variants import find_variant

router = APIRouter(prefix='/api/orders', tags=['orders'])
Reference = Annotated[int, Field(strict=True, gt=0)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]


class OrderLine(BaseModel):
    product_id: Reference
    variant_id: Reference | None = None
    quantity: Annotated[int, Field(strict=True, ge=1, le=999)]
    unit_price: Amount
    line_discount: Amount = 0
    notes: Notes = ''


class DraftInput(BaseModel):
    customer_id: Reference
    items: Annotated[list[OrderLine], Field(max_length=100)]
    order_discount: Amount = 0
    notes: Notes = ''
    version: Reference | None = None


class Confirmation(BaseModel):
    version: Reference
    received_deposit: Amount


def order_totals(items: list[dict], order_discount: int) -> dict:
    gross = sum(item['quantity'] * item['unit_price'] for item in items)
    discount = sum(item['line_discount'] for item in items)
    if gross > MAX_VND:
        raise HTTPException(status_code=422, detail='Tổng tiền hàng vượt giới hạn lưu trữ.')
    if any(item['line_discount'] > item['quantity'] * item['unit_price'] for item in items):
        raise HTTPException(status_code=422, detail='Giảm giá dòng vượt tiền hàng của dòng đó.')
    if order_discount > gross - discount:
        raise HTTPException(status_code=422, detail='Giảm giá toàn đơn vượt số tiền hàng còn lại.')
    return {'gross_amount': gross, 'line_discount_total': discount, 'total_amount': gross - discount - order_discount}


def snapshot_item(conn: Connection, item: dict) -> dict:
    product = find_product(conn, item['product_id'])
    if not product['active']:
        raise HTTPException(status_code=409, detail=f"Sản phẩm {product['sku']} đã ngừng bán.")
    variant = None
    if item['variant_id'] is not None:
        variant = find_variant(conn, product['id'], item['variant_id'], product['sale_price'])
        if not variant['active']:
            raise HTTPException(status_code=409, detail=f"Biến thể của {product['sku']} đã ngừng bán.")
    return {'sku': product['sku'], 'name': product['name'],
            'attributes': [variant[key] for key in ('color', 'size', 'style') if variant[key]] if variant else [],
            'set': load_set(conn, product['id'])}


def suggested_deposit(conn: Connection, items: list[dict]) -> int | None:
    threshold = conn.execute(text("SELECT value FROM shop_settings WHERE key = 'high_value_set_threshold'")).scalar()
    result = 0
    for item in items:
        set_config = item['product_snapshot']['set']
        if set_config is not None and not threshold:
            return None
        unit_deposit = (item['unit_price'] + 1) // 2 if set_config is not None and item['unit_price'] >= int(threshold) else 50_000
        result += unit_deposit * item['quantity']
    if result > MAX_VND:
        raise HTTPException(status_code=422, detail='Tổng cọc yêu cầu vượt giới hạn lưu trữ.')
    return result


def load_order(conn: Connection, order_id: int) -> dict:
    order = conn.execute(text('''
        SELECT o.*, c.name AS customer_name, c.instagram AS customer_instagram FROM orders AS o
        JOIN customers AS c ON c.id = o.customer_id WHERE o.id = :id
    '''), {'id': order_id}).mappings().one_or_none()
    if order is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy đơn hàng.')
    rows = conn.execute(text('SELECT * FROM order_items WHERE order_id = :id ORDER BY id'),
                        {'id': order_id}).mappings().all()
    items = [dict(row) | {'product_snapshot': json.loads(row['product_snapshot'])} for row in rows]
    received = conn.execute(text('SELECT COALESCE(SUM(amount), 0) FROM order_payments WHERE order_id = :id'),
                            {'id': order_id}).scalar_one()
    return dict(order) | {'items': items, 'received_deposit': received} | order_totals(items, order['order_discount'])


@router.get('')
def list_orders(engine: AdminDatabase, offset: Annotated[int, Query(ge=0)] = 0):
    with engine.connect() as conn:
        rows = conn.execute(text('''
            SELECT o.id, o.status, o.confirmed_at, c.name AS customer_name, c.instagram AS customer_instagram,
                   COALESCE(SUM(i.quantity * i.unit_price - i.line_discount), 0) - o.order_discount AS total_amount
            FROM orders AS o JOIN customers AS c ON c.id = o.customer_id
            LEFT JOIN order_items AS i ON i.order_id = o.id
            GROUP BY o.id ORDER BY o.status = 'draft' DESC, o.id DESC LIMIT 51 OFFSET :offset
        '''), {'offset': offset}).mappings().all()
    return {'items': rows[:50], 'has_more': len(rows) > 50}


@router.get('/draft')
def get_draft(engine: AdminDatabase):
    with engine.connect() as conn:
        order_id = conn.execute(text("SELECT id FROM orders WHERE status = 'draft'")).scalar_one_or_none()
        return load_order(conn, order_id) if order_id is not None else None


@router.put('/draft')
def save_draft(payload: DraftInput, engine: AdminDatabase):
    items = [item.model_dump() for item in payload.items]
    order_totals(items, payload.order_discount)
    values = payload.model_dump(exclude={'items'})
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        find_customer(conn, payload.customer_id)
        existing = conn.execute(text("SELECT id, version FROM orders WHERE status = 'draft'")).mappings().one_or_none()
        if payload.version != (existing['version'] if existing else None):
            raise HTTPException(status_code=409, detail='Đơn nháp đã thay đổi. Hãy tải lại.')
        for item in items:
            item['product_snapshot'] = snapshot_item(conn, item)
        required = suggested_deposit(conn, items)
        if existing:
            order_id = existing['id']
            conn.execute(text('''
                UPDATE orders SET customer_id = :customer_id, notes = :notes, order_discount = :order_discount,
                                  required_deposit = :required, version = version + 1 WHERE id = :id
            '''), values | {'id': order_id, 'required': required})
            conn.execute(text('DELETE FROM order_items WHERE order_id = :id'), {'id': order_id})
        else:
            result = conn.execute(text('''
                INSERT INTO orders (customer_id, status, notes, order_discount, required_deposit)
                VALUES (:customer_id, 'draft', :notes, :order_discount, :required)
            '''), values | {'required': required})
            order_id = result.lastrowid
        if items:
            conn.execute(text('''
                INSERT INTO order_items (order_id, product_id, variant_id, product_snapshot, quantity, unit_price, line_discount, notes)
                VALUES (:order_id, :product_id, :variant_id, :product_snapshot, :quantity, :unit_price, :line_discount, :notes)
            '''), [item | {'order_id': order_id, 'product_snapshot': json.dumps(item['product_snapshot'], ensure_ascii=False)}
                   for item in items])
        return load_order(conn, order_id)


@router.post('/{order_id}/confirm')
def confirm_order(order_id: int, payload: Confirmation, engine: AdminDatabase):
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        order = load_order(conn, order_id)
        if order['status'] != 'draft' or order['version'] != payload.version:
            raise HTTPException(status_code=409, detail='Đơn này đã thay đổi hoặc đã chốt. Hãy tải lại.')
        if not order['items']:
            raise HTTPException(status_code=422, detail='Thêm ít nhất một dòng sản phẩm trước khi chốt đơn.')
        now = int(time.time())
        conn.execute(text("UPDATE orders SET status = 'confirmed', confirmed_at = :now, version = version + 1 WHERE id = :id"),
                     {'now': now, 'id': order_id})
        if payload.received_deposit:
            conn.execute(text('INSERT INTO order_payments (order_id, amount, recorded_at) VALUES (:id, :amount, :now)'),
                         {'id': order_id, 'amount': payload.received_deposit, 'now': now})
        return load_order(conn, order_id)


@router.get('/{order_id}')
def get_order(order_id: int, engine: AdminDatabase):
    with engine.connect() as conn:
        return load_order(conn, order_id)
