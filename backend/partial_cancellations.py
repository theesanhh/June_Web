import json
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text

from backend.auth import AuthDatabase, require_admin
from backend.catalog import Amount
from backend.order_amendments import has_shipment
from backend.orders import Reference, load_order, order_totals, suggested_deposit

router = APIRouter(prefix='/api/orders', tags=['orders'], dependencies=[Depends(require_admin)])


class PartialCancellation(BaseModel):
    request_id: UUID
    version: Reference
    order_item_id: Reference
    quantity: Annotated[int, Field(strict=True, ge=1, le=999)]
    forfeited_deposit: Amount
    remaining_line_discount: Amount
    remaining_order_discount: Amount
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


@router.post('/{order_id}/partial-cancellations')
def cancel_purchased_items(order_id: int, payload: PartialCancellation, engine: AuthDatabase):
    values = payload.model_dump(exclude={'request_id'})
    fingerprint = json.dumps(values, ensure_ascii=False)
    key = str(payload.request_id)
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        previous = conn.execute(text('''
            SELECT i.order_id, p.request_payload FROM partial_cancellations p JOIN order_items i ON i.id = p.order_item_id
            WHERE p.request_id = :key
        '''), {'key': key}).one_or_none()
        if previous:
            if tuple(previous) != (order_id, fingerprint):
                raise HTTPException(status_code=409, detail='Mã yêu cầu đã dùng cho thao tác hủy khác.')
            return load_order(conn, order_id)
        order = load_order(conn, order_id)
        if order['status'] != 'confirmed' or order['version'] != payload.version or has_shipment(conn, order_id):
            raise HTTPException(status_code=409, detail='Đơn đã thay đổi hoặc đã có lần giao. Tải lại trước khi hủy một phần.')
        item = next((line for line in order['items'] if line['id'] == payload.order_item_id), None)
        if item is None or item['product_snapshot']['set'] is not None:
            raise HTTPException(status_code=422, detail='Chọn dòng sản phẩm lẻ đã đặt để hủy một phần.')
        purchased = conn.execute(text('''
            SELECT COALESCE(SUM(quantity), 0) FROM effective_purchase_allocations WHERE order_item_id = :order_item_id
        '''), values).scalar_one()
        if payload.quantity > min(item['quantity'], purchased - item['cancelled_quantity']):
            raise HTTPException(status_code=409, detail='Số lượng hủy vượt phần đã đặt còn hiệu lực của dòng.')
        if payload.forfeited_deposit > order['received_deposit'] - order['forfeited_deposit']:
            raise HTTPException(status_code=422, detail='Số tiền giữ lại vượt tiền cọc còn lại của đơn.')

        remaining = item['quantity'] - payload.quantity
        remaining_line = item | {'quantity': remaining, 'line_discount': payload.remaining_line_discount}
        items = [line for line in order['items'] if line['id'] != item['id']]
        if remaining:
            items.append(remaining_line)
        elif payload.remaining_line_discount:
            raise HTTPException(status_code=422, detail='Dòng đã hủy hết không còn khoản giảm giá.')
        if not items:
            raise HTTPException(status_code=422, detail='Hãy dùng hủy toàn bộ khi đơn không còn sản phẩm.')
        order_totals(items, payload.remaining_order_discount)
        required = suggested_deposit(conn, order['customer_id'], items)
        conn.execute(text('''
            UPDATE order_items SET cancelled_quantity = cancelled_quantity + :quantity, line_discount = :remaining_line_discount
            WHERE id = :order_item_id
        '''), values)
        conn.execute(text('''
            INSERT INTO partial_cancellations (order_item_id, quantity, forfeited_deposit, previous_line_discount,
                remaining_line_discount, previous_order_discount, remaining_order_discount, reason, cancelled_at, request_id, request_payload)
            VALUES (:order_item_id, :quantity, :forfeited_deposit, :line_discount,
                :remaining_line_discount, :order_discount, :remaining_order_discount, :reason, :now, :key, :payload)
        '''), values | {'line_discount': item['line_discount'], 'order_discount': order['order_discount'],
                        'now': int(time.time()), 'key': key, 'payload': fingerprint})
        conn.execute(text('''
            UPDATE orders SET order_discount = :discount, required_deposit = :required, version = version + 1 WHERE id = :id
        '''), {'id': order_id, 'discount': payload.remaining_order_discount, 'required': required})
        return load_order(conn, order_id)
