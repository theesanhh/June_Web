import json
import time
from datetime import date, datetime, time as clock_time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.auth import AdminDatabase
from backend.catalog import Amount, find_product
from backend.customers import find_customer
from backend.deposit_exemptions import VIETNAM, exemption_status
from backend.product_sets import load_set
from backend.settings import MAX_VND
from backend.variants import find_variant

router = APIRouter(prefix='/api/orders', tags=['orders'])
Reference = Annotated[int, Field(strict=True, gt=0)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
TRASH_RETENTION_SECONDS = 30 * 24 * 60 * 60


class OrderLine(BaseModel):
    product_id: Reference
    variant_id: Reference | None = None
    quantity: Annotated[int, Field(strict=True, ge=1, le=999)]
    unit_price: Amount
    line_discount: Amount = 0
    sale_class: Literal['normal', 'sale'] | None = 'normal'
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


class DepositInput(BaseModel):
    request_id: UUID
    amount: Annotated[int, Field(strict=True, gt=0, le=MAX_VND)]
    received_on: date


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


def suggested_deposit(conn: Connection, customer_id: int, items: list[dict]) -> int | None:
    threshold = conn.execute(text("SELECT value FROM shop_settings WHERE key = 'high_value_set_threshold'")).scalar()
    exemption = exemption_status(conn, customer_id)
    result = 0
    for item in items:
        set_config = item['product_snapshot']['set']
        if exemption['active'] and (set_config is None or exemption['high_value_sets']):
            continue
        if set_config is not None and not threshold:
            return None
        high_value_set = set_config is not None and item['unit_price'] >= int(threshold)
        if exemption['active'] and not high_value_set:
            continue
        unit_deposit = (item['unit_price'] + 1) // 2 if high_value_set else 50_000
        result += unit_deposit * item['quantity']
    if result > MAX_VND:
        raise HTTPException(status_code=422, detail='Tổng cọc yêu cầu vượt giới hạn lưu trữ.')
    return result


def load_order(conn: Connection, order_id: int) -> dict:
    order = conn.execute(text('''
        SELECT o.*, c.name AS customer_name, c.instagram AS customer_instagram FROM orders AS o
        JOIN customers AS c ON c.id = o.customer_id WHERE o.id = :id AND o.trashed_at IS NULL
    '''), {'id': order_id}).mappings().one_or_none()
    if order is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy đơn hàng.')
    rows = conn.execute(text('''
        SELECT * FROM order_items WHERE order_id = :id AND removed_at IS NULL AND quantity > cancelled_quantity ORDER BY id
    '''),
                        {'id': order_id}).mappings().all()
    purchased = dict(conn.execute(text('''
        SELECT a.order_item_id, SUM(a.quantity) FROM effective_purchase_allocations a
        JOIN order_items i ON i.id = a.order_item_id WHERE i.order_id = :id GROUP BY a.order_item_id
    '''), {'id': order_id}).tuples().all())
    items = [dict(row) | {'product_snapshot': json.loads(row['product_snapshot']),
                          'quantity': row['quantity'] - row['cancelled_quantity'],
                          'purchased_remaining': max(0, purchased.get(row['id'], 0) - row['cancelled_quantity'])} for row in rows]
    payments = conn.execute(text('''
        SELECT id, amount, recorded_at FROM order_payments WHERE order_id = :id ORDER BY recorded_at, id
    '''), {'id': order_id}).mappings().all()
    partial = conn.execute(text('''
        SELECT p.id, p.order_item_id, p.quantity, p.forfeited_deposit, p.reason, p.cancelled_at,
               json_extract(i.product_snapshot, '$.name') AS product_name
        FROM partial_cancellations p JOIN order_items i ON i.id = p.order_item_id WHERE i.order_id = :id ORDER BY p.id
    '''), {'id': order_id}).mappings().all()
    cancellation = None
    if order['status'] == 'cancelled':
        row = conn.execute(text('''
            SELECT reason, disposition, amount, cancelled_at, refund_at, had_purchases FROM order_cancellations WHERE order_id = :id
        '''), {'id': order_id}).mappings().one_or_none()
        cancellation = dict(row) if row else None
    return (dict(order) | {'items': items, 'payments': [dict(payment) for payment in payments],
                           'received_deposit': sum(payment['amount'] for payment in payments), 'cancellation': cancellation,
                           'partial_cancellations': [dict(event) for event in partial],
                           'forfeited_deposit': sum(event['forfeited_deposit'] for event in partial)}
            | order_totals(items, order['order_discount']))


def purge_expired_drafts(conn: Connection, cutoff: int) -> None:
    conn.execute(text('''
        DELETE FROM order_items WHERE order_id IN (SELECT id FROM orders WHERE status = 'draft' AND trashed_at <= :cutoff)
    '''), {'cutoff': cutoff})
    conn.execute(text("DELETE FROM orders WHERE status = 'draft' AND trashed_at <= :cutoff"), {'cutoff': cutoff})


@router.get('')
def list_orders(engine: AdminDatabase, offset: Annotated[int, Query(ge=0)] = 0):
    with engine.connect() as conn:
        rows = conn.execute(text('''
            SELECT o.id, o.status, o.confirmed_at, c.name AS customer_name, c.instagram AS customer_instagram,
                   COALESCE(SUM((i.quantity - i.cancelled_quantity) * i.unit_price - i.line_discount), 0) - o.order_discount AS total_amount
            FROM orders AS o JOIN customers AS c ON c.id = o.customer_id
            LEFT JOIN order_items AS i ON i.order_id = o.id AND i.removed_at IS NULL AND i.quantity > i.cancelled_quantity
            WHERE o.trashed_at IS NULL
            GROUP BY o.id ORDER BY o.status = 'draft' DESC, o.id DESC LIMIT 51 OFFSET :offset
        '''), {'offset': offset}).mappings().all()
    return {'items': rows[:50], 'has_more': len(rows) > 50}


@router.get('/draft')
def get_draft(engine: AdminDatabase):
    with engine.connect() as conn:
        order_id = conn.execute(text("SELECT id FROM orders WHERE status = 'draft' AND trashed_at IS NULL")).scalar_one_or_none()
        return load_order(conn, order_id) if order_id is not None else None


@router.put('/draft')
def save_draft(payload: DraftInput, engine: AdminDatabase):
    items = [item.model_dump() for item in payload.items]
    order_totals(items, payload.order_discount)
    values = payload.model_dump(exclude={'items'})
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        find_customer(conn, payload.customer_id)
        existing = conn.execute(text("SELECT id, version FROM orders WHERE status = 'draft' AND trashed_at IS NULL")).mappings().one_or_none()
        if payload.version != (existing['version'] if existing else None):
            raise HTTPException(status_code=409, detail='Đơn nháp đã thay đổi. Hãy tải lại.')
        purge_expired_drafts(conn, int(time.time()) - TRASH_RETENTION_SECONDS)
        for item in items:
            item['product_snapshot'] = snapshot_item(conn, item)
        required = suggested_deposit(conn, payload.customer_id, items)
        if existing:
            order_id = existing['id']
            conn.execute(text('''
                UPDATE orders SET customer_id = :customer_id, notes = :notes, order_discount = :order_discount,
                                  required_deposit = :required, version = version + 1 WHERE id = :id
            '''), values | {'id': order_id, 'required': required})
            conn.execute(text('DELETE FROM order_items WHERE order_id = :id'), {'id': order_id})
        else:
            order_id = conn.execute(text('UPDATE order_id_sequence SET last_id = last_id + 1 WHERE id = 1 RETURNING last_id')).scalar_one()
            conn.execute(text('''
                INSERT INTO orders (id, customer_id, status, notes, order_discount, required_deposit)
                VALUES (:id, :customer_id, 'draft', :notes, :order_discount, :required)
            '''), values | {'id': order_id, 'required': required})
        if items:
            conn.execute(text('''
                INSERT INTO order_items (order_id, product_id, variant_id, product_snapshot, quantity, unit_price, line_discount, notes, sale_class)
                VALUES (:order_id, :product_id, :variant_id, :product_snapshot, :quantity, :unit_price, :line_discount, :notes, :sale_class)
            '''), [item | {'order_id': order_id, 'product_snapshot': json.dumps(item['product_snapshot'], ensure_ascii=False)}
                   for item in items])
        return load_order(conn, order_id)


@router.get('/trash')
def list_trash(engine: AdminDatabase):
    cutoff = int(time.time()) - TRASH_RETENTION_SECONDS
    with engine.connect() as conn:
        rows = conn.execute(text('''
            SELECT o.id, o.trashed_at, c.name AS customer_name, c.instagram AS customer_instagram
            FROM orders o JOIN customers c ON c.id = o.customer_id
            WHERE o.status = 'draft' AND o.trashed_at > :cutoff ORDER BY o.trashed_at DESC, o.id DESC
        '''), {'cutoff': cutoff}).mappings().all()
    return [dict(row) | {'expires_at': row['trashed_at'] + TRASH_RETENTION_SECONDS} for row in rows]


@router.delete('/{order_id}/draft')
def discard_draft(order_id: int, version: Annotated[int, Query(ge=1)], engine: AdminDatabase):
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        now = int(time.time())
        purge_expired_drafts(conn, now - TRASH_RETENTION_SECONDS)
        result = conn.execute(text('''
            UPDATE orders SET trashed_at = :time, version = version + 1
            WHERE id = :id AND status = 'draft' AND trashed_at IS NULL AND version = :version
        '''), {'time': now, 'id': order_id, 'version': version})
        if result.rowcount != 1:
            replay = conn.execute(text('''
                SELECT 1 FROM orders WHERE id = :id AND status = 'draft' AND trashed_at IS NOT NULL AND version = :next
            '''), {'id': order_id, 'next': version + 1}).scalar()
            if not replay:
                raise HTTPException(status_code=409, detail='Bản nháp đã thay đổi hoặc không còn tồn tại.')
        return {'id': order_id}


@router.post('/trash/{order_id}/restore')
def restore_draft(order_id: int, engine: AdminDatabase):
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        cutoff = int(time.time()) - TRASH_RETENTION_SECONDS
        if conn.execute(text("SELECT 1 FROM orders WHERE status = 'draft' AND trashed_at IS NULL LIMIT 1")).scalar():
            raise HTTPException(status_code=409, detail='Đã có một đơn nháp. Hãy chốt hoặc đưa bản nháp đó vào thùng rác trước.')
        result = conn.execute(text('''
            UPDATE orders SET trashed_at = NULL, version = version + 1
            WHERE id = :id AND status = 'draft' AND trashed_at > :cutoff
        '''), {'id': order_id, 'cutoff': cutoff})
        if result.rowcount != 1:
            raise HTTPException(status_code=404, detail='Không tìm thấy bản nháp còn thời hạn khôi phục.')
        purge_expired_drafts(conn, cutoff)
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
        required = suggested_deposit(conn, order['customer_id'], order['items'])
        conn.execute(text('''
            UPDATE orders SET status = 'confirmed', confirmed_at = :now, required_deposit = :required, version = version + 1 WHERE id = :id
        '''), {'now': now, 'id': order_id, 'required': required})
        if payload.received_deposit:
            conn.execute(text('INSERT INTO order_payments (order_id, amount, recorded_at) VALUES (:id, :amount, :now)'),
                         {'id': order_id, 'amount': payload.received_deposit, 'now': now})
        return load_order(conn, order_id)


@router.get('/{order_id}')
def get_order(order_id: int, engine: AdminDatabase):
    with engine.connect() as conn:
        return load_order(conn, order_id)


@router.post('/{order_id}/payments', status_code=201)
def add_deposit(order_id: int, payload: DepositInput, engine: AdminDatabase):
    if payload.received_on > datetime.now(VIETNAM).date():
        raise HTTPException(status_code=422, detail='Ngày nhận tiền không thể ở tương lai.')
    received_at = int(datetime.combine(payload.received_on, clock_time(), VIETNAM).timestamp())
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        request_id = str(payload.request_id)
        previous = conn.execute(text('''
            SELECT order_id, amount, recorded_at FROM order_payments WHERE request_id = :key
        '''), {'key': request_id}).mappings().one_or_none()
        if previous is not None:
            if (previous['order_id'], previous['amount'], previous['recorded_at']) != (order_id, payload.amount, received_at):
                raise HTTPException(status_code=409, detail='Mã yêu cầu đã dùng cho giao dịch khác.')
            return load_order(conn, order_id)
        order = load_order(conn, order_id)
        if order['status'] not in {'confirmed', 'completed'}:
            raise HTTPException(status_code=409, detail='Chỉ ghi nhận tiền thực nhận cho đơn đã chốt.')
        if order['received_deposit'] + payload.amount > MAX_VND:
            raise HTTPException(status_code=422, detail='Tổng tiền đã nhận vượt giới hạn lưu trữ.')
        conn.execute(text('''
            INSERT INTO order_payments (order_id, amount, recorded_at, request_id) VALUES (:order, :amount, :time, :key)
        '''), {'order': order_id, 'amount': payload.amount, 'time': received_at, 'key': request_id})
        conn.execute(text('UPDATE orders SET version = version + 1 WHERE id = :id'), {'id': order_id})
        return load_order(conn, order_id)
