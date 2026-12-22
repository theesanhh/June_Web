import json
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.auth import AuthDatabase, require_admin
from backend.catalog import Amount
from backend.orders import Reference, load_order
from backend.set_fulfillment import set_progress
from backend.settings import MAX_VND
from backend.shipping import SPLIT_SHIPPING_FEE, ShipmentRecipient, fulfillment_lines, shipment_detail

router = APIRouter(prefix='/api/shipments/set-components', tags=['shipping'], dependencies=[Depends(require_admin)])


class ComponentQuote(BaseModel):
    order_item_id: Reference
    component_position: Annotated[int, Field(strict=True, ge=0, le=99)]
    quantity: Annotated[int, Field(strict=True, ge=1, le=998001)]
    goods_value: Amount | None = None
    shipping_fee: Amount | None = None
    service_fee: Amount = 0
    deposit_applied: Amount = 0
    customer_requested_split: bool = False


class ComponentShipment(ComponentQuote, ShipmentRecipient):
    request_id: UUID
    expected_cod: Amount
    expected_goods: Amount


AMOUNTS_ALLOCATED = text('''
    SELECT COALESCE((SELECT SUM(p.goods_value) FROM shipment_item_parts p WHERE p.order_item_id = :id), 0) AS part_goods,
           COALESCE((SELECT SUM(p.line_discount) FROM shipment_item_parts p WHERE p.order_item_id = :id), 0) +
           COALESCE((SELECT SUM(s.line_discount) FROM shipment_items s WHERE s.order_item_id = :id), 0) AS discount
''')


def component_quote(conn: Connection, payload: ComponentQuote) -> tuple[dict, dict]:
    item = next((row for row in fulfillment_lines(conn) if row['id'] == payload.order_item_id), None)
    if item is None or item['product_snapshot']['set'] is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy dòng set đang chờ giao.')
    parts = set_progress(conn, item)
    selected = next((part for part in parts if part['position'] == payload.component_position), None)
    if selected is None or payload.quantity > selected['ready']:
        raise HTTPException(status_code=409, detail='Số thành phần giao vượt hàng tốt đã kiểm và chưa được giữ cho lần giao khác.')
    prior_shipping = conn.execute(text('''
        SELECT 1 FROM shipment_order_items s JOIN order_items i ON i.id = s.order_item_id WHERE i.order_id = :id LIMIT 1
    '''), {'id': item['order_id']}).scalar()
    if not prior_shipping and not payload.customer_requested_split:
        raise HTTPException(status_code=422, detail='Xác nhận khách yêu cầu giao trước thành phần của set.')

    allocated = conn.execute(AMOUNTS_ALLOCATED, item).mappings().one()
    whole_value = item['quantity'] * item['unit_price']
    assigned = allocated['part_goods'] + item['reserved'] * item['unit_price']
    remaining_value = whole_value - assigned
    last_component = sum(part['unallocated'] for part in parts) == payload.quantity
    if last_component:
        if payload.goods_value is not None and payload.goods_value != remaining_value:
            raise HTTPException(status_code=422, detail='Thành phần cuối dùng giá trị tiền hàng còn lại của set.')
        goods = remaining_value
    else:
        if payload.goods_value is None or payload.goods_value > remaining_value:
            raise HTTPException(status_code=422, detail='Nhập giá trị giao trước trong phần tiền hàng còn lại của set.')
        goods = payload.goods_value
    line_discount = item['line_discount'] * (assigned + goods) // whole_value - allocated['discount'] if whole_value else 0
    discount_used = conn.execute(text('''
        SELECT COALESCE(SUM(amount), 0) FROM shipment_order_discounts WHERE order_id = :id
    '''), {'id': item['order_id']}).scalar_one()
    order_discount = min(goods - line_discount, item['order_discount'] - discount_used)
    shipping_fee = SPLIT_SHIPPING_FEE if payload.shipping_fee is None else payload.shipping_fee
    due = goods - line_discount - order_discount + payload.service_fee + shipping_fee
    if due > MAX_VND:
        raise HTTPException(status_code=422, detail='Giá trị lần giao vượt giới hạn lưu trữ.')

    original = load_order(conn, item['order_id'])
    previous_deposit = conn.execute(text('''
        SELECT 1 FROM shipments h JOIN shipment_order_items s ON s.shipment_id = h.id JOIN order_items i ON i.id = s.order_item_id
        WHERE i.order_id = :id AND json_extract(h.amounts, '$.deposit_applied') > 0 LIMIT 1
    '''), {'id': item['order_id']}).scalar()
    available_deposit = original['received_deposit'] - original['forfeited_deposit']
    amounts = {'goods': goods, 'line_discount': line_discount, 'order_discount': order_discount, 'shipping_fee': shipping_fee,
               'service_fee': payload.service_fee, 'deposit_applied': payload.deposit_applied, 'cod': max(0, due - payload.deposit_applied),
               'excess_deposit': max(0, payload.deposit_applied - due), 'deposit_exceeds_recorded': payload.deposit_applied > available_deposit,
               'deposit_previously_applied': bool(previous_deposit), 'freeship_eligible': False, 'freeship_units': 0, 'split': True,
               'remaining_set_value': remaining_value - goods}
    return amounts, item


@router.get('/ready')
def ready_components(engine: AuthDatabase):
    with engine.connect() as conn:
        result = []
        for item in fulfillment_lines(conn):
            if item['product_snapshot']['set'] is None:
                continue
            parts = set_progress(conn, item)
            if not any(part['ready'] for part in parts):
                continue
            allocated = conn.execute(AMOUNTS_ALLOCATED, item).mappings().one()
            result.append({'order_item_id': item['id'], 'order_id': item['order_id'], 'customer_id': item['primary_customer_id'],
                           'customer_name': item['customer_name'], 'set_name': item['product_snapshot']['name'], 'parts': parts,
                           'remaining_value': (item['quantity'] - item['reserved']) * item['unit_price'] - allocated['part_goods']})
    return result


@router.post('/quote')
def quote_component(payload: ComponentQuote, engine: AuthDatabase):
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN')
        amounts, _ = component_quote(conn, payload)
        return amounts


@router.post('', status_code=201)
def reserve_component(payload: ComponentShipment, engine: AuthDatabase):
    values = payload.model_dump(exclude={'request_id'})
    encoded = json.dumps(values | {'kind': 'set_component'}, ensure_ascii=False)
    key = str(payload.request_id)
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        recent = conn.execute(text('SELECT id, request_payload FROM shipments WHERE request_id = :key'),
                              {'key': key}).mappings().one_or_none()
        if recent:
            if recent['request_payload'] != encoded:
                raise HTTPException(status_code=409, detail='Mã yêu cầu đã dùng cho lần giao khác.')
            return shipment_detail(conn, recent['id'])
        amounts, item = component_quote(conn, payload)
        if (amounts['goods'], amounts['cod']) != (payload.expected_goods, payload.expected_cod):
            raise HTTPException(status_code=409, detail='Tiền hàng hoặc COD đã thay đổi. Hãy tính lại trước khi soạn.')
        result = conn.execute(text('''
            INSERT INTO shipments (request_id, request_payload, status, recipient_name, recipient_phone,
                                   address, service_pending, amounts, created_at)
            VALUES (:key, :payload, 'picking', :recipient_name, :recipient_phone, :address, :service_pending, :amounts, :time)
        '''), values | {'key': key, 'payload': encoded, 'amounts': json.dumps(amounts), 'time': int(time.time())})
        shipment_id = result.lastrowid
        conn.execute(text('''
            INSERT INTO shipment_item_parts (shipment_id, order_item_id, component_position, quantity, goods_value, line_discount)
            VALUES (:shipment, :order_item_id, :component_position, :quantity, :goods, :line_discount)
        '''), values | amounts | {'shipment': shipment_id})
        conn.execute(text('''
            INSERT INTO shipment_order_discounts (shipment_id, order_id, amount) VALUES (:shipment, :order, :discount)
        '''), {'shipment': shipment_id, 'order': item['order_id'], 'discount': amounts['order_discount']})
        return shipment_detail(conn, shipment_id)
