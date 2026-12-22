import json
import time
from collections import defaultdict
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.auth import AdminDatabase
from backend.catalog import Amount
from backend.customers import Name, Phone, normalize_phone
from backend.inventory import reserved_stock
from backend.orders import Reference
from backend.settings import MAX_VND

router = APIRouter(prefix='/api/shipments', tags=['shipping'])
SPLIT_SHIPPING_FEE = 18_000


class SelectedLine(BaseModel):
    order_item_id: Reference
    quantity: Annotated[int, Field(strict=True, ge=1, le=999)]


class QuoteInput(BaseModel):
    items: Annotated[list[SelectedLine], Field(min_length=1, max_length=100)]
    customer_requested_split: bool = False
    shipping_fee: Amount | None = None
    service_fee: Amount = 0
    deposit_applied: Amount = 0

    @model_validator(mode='after')
    def distinct_lines(self):
        if len({item.order_item_id for item in self.items}) != len(self.items):
            raise ValueError('Mỗi dòng đơn hàng chỉ được chọn một lần.')
        return self


class ShipmentRecipient(BaseModel):
    recipient_name: Name
    recipient_phone: Phone
    address: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    service_pending: bool = False

    @field_validator('recipient_name', 'recipient_phone')
    @classmethod
    def required_recipient(cls, value: str) -> str:
        if not value:
            raise ValueError('Tên và số điện thoại người nhận là bắt buộc.')
        return value

    @field_validator('recipient_phone')
    @classmethod
    def recipient_phone_number(cls, value: str) -> str:
        return normalize_phone(value)


class ShipmentInput(QuoteInput, ShipmentRecipient):
    request_id: UUID
    expected_cod: Amount


def ready_quantity(snapshot: dict, received: dict[tuple[int, int], int]) -> int:
    config = snapshot['set']
    if not config:
        return received.get((-1, -1), 0)
    keys = [(position, -1) if config['supplier_mode'] == 'components' else (-1, position)
            for position in range(len(config['components']))]
    return min(received.get(key, 0) // part['quantity'] for key, part in zip(keys, config['components']))


def fulfillment_lines(conn: Connection) -> list[dict]:
    lines = conn.execute(text('''
        SELECT i.*, o.order_discount, o.customer_id, COALESCE(link.primary_id, o.customer_id) AS primary_customer_id,
               c.name AS customer_name, c.instagram AS customer_instagram
        FROM order_items i JOIN orders o ON o.id = i.order_id
        JOIN customers c ON c.id = o.customer_id LEFT JOIN customer_links link ON link.linked_id = c.id
        WHERE o.status = 'confirmed' AND i.removed_at IS NULL AND i.quantity > i.cancelled_quantity ORDER BY o.confirmed_at, i.id
    ''')).mappings().all()
    received_rows = conn.execute(text('''
        SELECT order_item_id, purchase_position, received_position, SUM(good) AS good
        FROM goods_receipt_lines GROUP BY order_item_id, purchase_position, received_position
    ''')).mappings().all()
    received: dict[int, dict] = defaultdict(dict)
    for row in received_rows:
        received[row['order_item_id']][(row['purchase_position'], row['received_position'])] = row['good']
    reserved = dict(conn.execute(text('SELECT order_item_id, SUM(quantity) FROM shipment_items GROUP BY order_item_id')).tuples().all())
    component_started = set(conn.execute(text('SELECT DISTINCT order_item_id FROM shipment_item_parts')).scalars().all())
    stock = reserved_stock(conn)
    result = []
    for row in lines:
        snapshot = json.loads(row['product_snapshot'])
        shipped = reserved.get(row['id'], 0)
        active_quantity = row['quantity'] - row['cancelled_quantity']
        ready = min(active_quantity, ready_quantity(snapshot, received[row['id']]) + stock.get(row['id'], 0))
        partial = row['id'] in component_started
        result.append(dict(row) | {'product_snapshot': snapshot, 'reserved': shipped, 'ready': max(ready - shipped, 0),
                                   'quantity': active_quantity, 'partial_components': partial})
    return result


def quote_shipment(conn: Connection, payload: QuoteInput) -> tuple[dict, list[dict], dict[int, int]]:
    all_lines = fulfillment_lines(conn)
    by_id = {item['id']: item for item in all_lines}
    included = {}
    order_amounts: dict[int, int] = defaultdict(int)
    order_discounts = {}
    buyer_ids = set()
    goods = line_discount = freeship_units = 0
    for selection in payload.items:
        line = by_id.get(selection.order_item_id)
        if line is None or line['partial_components'] or selection.quantity > line['ready']:
            raise HTTPException(status_code=409, detail='Số lượng giao vượt hàng tốt đã kiểm và chưa được soạn.')
        count = selection.quantity
        buyer_ids.add(line['primary_customer_id'])
        gross = line['unit_price'] * count
        prorated = (line['line_discount'] * (line['reserved'] + count) // line['quantity']
                   - line['line_discount'] * line['reserved'] // line['quantity'])
        goods += gross
        line_discount += prorated
        order_amounts[line['order_id']] += gross - prorated
        order_discounts[line['order_id']] = line['order_discount']
        config = line['product_snapshot']['set']
        freeship_units += count * (config['freeship_units'] if config else 1)
        included[line['id']] = {'order_item_id': line['id'], 'quantity': count, 'line_discount': prorated}
    if len(buyer_ids) != 1:
        raise HTTPException(status_code=422, detail='Chỉ gộp đơn thuộc cùng một khách hàng.')

    relevant = [line for line in all_lines if line['order_id'] in order_amounts]
    previously_split_orders = {line['order_id'] for line in relevant if line['reserved'] or line['partial_components']}
    first_partial = any(line['order_id'] not in previously_split_orders
                        and included.get(line['id'], {}).get('quantity', 0) < line['quantity'] for line in relevant)
    split = any(line['reserved'] or line['partial_components'] or included.get(line['id'], {}).get('quantity', 0) < line['quantity']
                for line in relevant)
    if first_partial and not payload.customer_requested_split:
        raise HTTPException(status_code=422, detail='Xác nhận khách yêu cầu giao trước khi tách đơn.')

    prior_discounts = dict(conn.execute(text('''
        SELECT order_id, SUM(amount) FROM shipment_order_discounts GROUP BY order_id
    ''')).tuples().all())
    discounts = {order_id: min(amount, order_discounts[order_id] - prior_discounts.get(order_id, 0))
                 for order_id, amount in order_amounts.items()}
    eligible = not split and freeship_units >= 3 and goods >= 500_000
    shipping_fee = payload.shipping_fee
    if shipping_fee is None:
        if eligible:
            shipping_fee = 0
        elif split:
            shipping_fee = SPLIT_SHIPPING_FEE
        else:
            raise HTTPException(status_code=422, detail='Nhập phí ship khách trả cho lần giao này.')

    already_applied = conn.execute(text('''
        SELECT 1 FROM shipments WHERE json_extract(amounts, '$.deposit_applied') > 0
        AND id IN (SELECT s.shipment_id FROM shipment_order_items s JOIN order_items i ON i.id = s.order_item_id
                     WHERE i.order_id IN (SELECT value FROM json_each(:orders)))
        LIMIT 1
    '''), {'orders': json.dumps(list(order_amounts))}).scalar()
    received = conn.execute(text('''
        SELECT (SELECT COALESCE(SUM(amount), 0) FROM order_payments WHERE order_id IN (SELECT value FROM json_each(:orders)))
             - (SELECT COALESCE(SUM(p.forfeited_deposit), 0) FROM partial_cancellations p
                JOIN order_items i ON i.id = p.order_item_id WHERE i.order_id IN (SELECT value FROM json_each(:orders)))
    '''), {'orders': json.dumps(list(order_amounts))}).scalar_one()
    due = goods - line_discount - sum(discounts.values()) + payload.service_fee + shipping_fee
    if max(due, goods) > MAX_VND:
        raise HTTPException(status_code=422, detail='Giá trị lần giao vượt giới hạn lưu trữ.')
    amounts = {'goods': goods, 'line_discount': line_discount, 'order_discount': sum(discounts.values()),
               'shipping_fee': shipping_fee, 'service_fee': payload.service_fee, 'deposit_applied': payload.deposit_applied,
               'cod': max(0, due - payload.deposit_applied), 'excess_deposit': max(0, payload.deposit_applied - due),
               'deposit_exceeds_recorded': payload.deposit_applied > received, 'deposit_previously_applied': bool(already_applied),
               'freeship_eligible': eligible, 'freeship_units': freeship_units, 'split': split}
    return amounts, list(included.values()), discounts


def shipment_detail(conn: Connection, shipment_id: int) -> dict:
    saved = conn.execute(text('''
        SELECT id, status, recipient_name, recipient_phone, address, service_pending, amounts, created_at, packed_at,
               carrier, tracking_code, dispatched_at, delivered_at, failure_source, failure_notes, failed_at, returned_at
        FROM shipments WHERE id = :id
    '''), {'id': shipment_id}).mappings().one_or_none()
    if saved is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy lần giao.')
    items = conn.execute(text('''
        SELECT s.order_item_id, s.quantity, s.line_discount, i.order_id, i.unit_price, i.product_snapshot, i.notes
        FROM shipment_items s JOIN order_items i ON i.id = s.order_item_id
        WHERE s.shipment_id = :id ORDER BY i.order_id, i.id
    '''), {'id': shipment_id}).mappings().all()
    parts = conn.execute(text('''
        SELECT p.order_item_id, p.component_position, p.quantity, p.goods_value, p.line_discount, i.order_id, i.product_snapshot, i.notes
        FROM shipment_item_parts p JOIN order_items i ON i.id = p.order_item_id
        WHERE p.shipment_id = :id ORDER BY p.order_item_id, p.component_position
    '''), {'id': shipment_id}).mappings().all()
    contents = [dict(item) | {'product_snapshot': json.loads(item['product_snapshot'])} for item in items]
    for row in parts:
        parent = json.loads(row['product_snapshot'])
        part = parent['set']['components'][row['component_position']]
        snapshot = {'sku': part['sku'], 'name': part['name'], 'attributes': [part[key] for key in ('color', 'size', 'style') if part[key]]}
        contents.append(dict(row) | {'product_snapshot': snapshot, 'parent_set': parent['name']})
    buyers = conn.execute(text('''
        SELECT DISTINCT c.id, c.name, c.instagram FROM shipment_order_items s JOIN order_items i ON i.id = s.order_item_id
        JOIN orders o ON o.id = i.order_id JOIN customers c ON c.id = o.customer_id WHERE s.shipment_id = :id ORDER BY c.id
    '''), {'id': shipment_id}).mappings().all()
    bom = conn.execute(text('''
        SELECT customer_id, counted, notes, decided_at FROM customer_bom_records WHERE shipment_id = :id
    '''), {'id': shipment_id}).mappings().one_or_none()
    return dict(saved) | {'service_pending': bool(saved['service_pending']), 'amounts': json.loads(saved['amounts']),
                          'buyers': buyers, 'bom': dict(bom) | {'counted': bool(bom['counted'])} if bom else None,
                          'items': contents}


@router.get('/ready')
def list_ready(engine: AdminDatabase):
    with engine.connect() as conn:
        return [line for line in fulfillment_lines(conn) if line['ready'] and not line['partial_components']]


@router.post('/quote')
def calculate_shipment(payload: QuoteInput, engine: AdminDatabase):
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN')
        amounts, _, _ = quote_shipment(conn, payload)
        return amounts


@router.get('')
def list_shipments(engine: AdminDatabase, offset: Annotated[int, Query(ge=0)] = 0):
    with engine.connect() as conn:
        rows = conn.execute(text('''
            SELECT id, status, recipient_name, created_at, json_extract(amounts, '$.cod') AS cod
            FROM shipments ORDER BY id DESC LIMIT 51 OFFSET :offset
        '''), {'offset': offset}).mappings().all()
    return {'items': rows[:50], 'has_more': len(rows) > 50}


@router.get('/{shipment_id}')
def get_shipment(shipment_id: int, engine: AdminDatabase):
    with engine.connect() as conn:
        return shipment_detail(conn, shipment_id)


@router.post('', status_code=201)
def prepare_shipment(payload: ShipmentInput, engine: AdminDatabase):
    request_id = str(payload.request_id)
    values = payload.model_dump(exclude={'request_id'})
    values['items'].sort(key=lambda item: item['order_item_id'])
    fingerprint = json.dumps(values, ensure_ascii=False)
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        existing = conn.execute(text('SELECT id, request_payload FROM shipments WHERE request_id = :key'),
                                {'key': request_id}).mappings().one_or_none()
        if existing is not None:
            if existing['request_payload'] != fingerprint:
                raise HTTPException(status_code=409, detail='Mã yêu cầu đã dùng cho lần giao khác.')
            return shipment_detail(conn, existing['id'])
        amounts, items, discounts = quote_shipment(conn, payload)
        if amounts['cod'] != payload.expected_cod:
            raise HTTPException(status_code=409, detail='COD đã thay đổi. Hãy tính lại trước khi soạn.')
        result = conn.execute(text('''
            INSERT INTO shipments (request_id, request_payload, status, recipient_name, recipient_phone,
                                   address, service_pending, amounts, created_at)
            VALUES (:key, :payload, 'picking', :recipient_name, :recipient_phone, :address, :service_pending, :amounts, :time)
        '''), values | {'key': request_id, 'payload': fingerprint, 'amounts': json.dumps(amounts), 'time': int(time.time())})
        shipment_id = result.lastrowid
        conn.execute(text('''
            INSERT INTO shipment_items (shipment_id, order_item_id, quantity, line_discount)
            VALUES (:shipment_id, :order_item_id, :quantity, :line_discount)
        '''), [item | {'shipment_id': shipment_id} for item in items])
        conn.execute(text('''
            INSERT INTO shipment_order_discounts (shipment_id, order_id, amount) VALUES (:shipment_id, :order_id, :amount)
        '''), [{'shipment_id': shipment_id, 'order_id': order_id, 'amount': amount} for order_id, amount in discounts.items()])
        return shipment_detail(conn, shipment_id)


@router.post('/{shipment_id}/pack')
def pack_shipment(shipment_id: int, engine: AdminDatabase):
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        shipment = shipment_detail(conn, shipment_id)
        if shipment['status'] == 'packed':
            return shipment
        if shipment['status'] != 'picking':
            raise HTTPException(status_code=409, detail='Chỉ đóng gói lần giao đang ở bước soạn hàng.')
        conn.execute(text("UPDATE shipments SET status = 'packed', packed_at = :now WHERE id = :id"),
                     {'id': shipment_id, 'now': int(time.time())})
        return shipment_detail(conn, shipment_id)
