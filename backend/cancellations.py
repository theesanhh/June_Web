import time
from datetime import date, datetime, time as clock_time
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints, model_validator
from sqlalchemy import text

from backend.auth import AdminDatabase
from backend.orders import Reference, VIETNAM, load_order

router = APIRouter(prefix='/api/orders', tags=['orders'])


class CancellationInput(BaseModel):
    version: Reference
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    disposition: Literal['refund', 'held_outside', 'forfeit']
    refunded_on: date | None = None

    @model_validator(mode='after')
    def refund_date(self):
        if (self.disposition == 'refund') != (self.refunded_on is not None):
            raise ValueError('Nhập ngày hoàn tiền thực tế khi xác nhận đã hoàn cọc.')
        if self.refunded_on and self.refunded_on > datetime.now(VIETNAM).date():
            raise ValueError('Ngày hoàn tiền không thể ở tương lai.')
        return self


@router.post('/{order_id}/cancel')
def cancel_order(order_id: int, payload: CancellationInput, engine: AdminDatabase):
    refund_at = int(datetime.combine(payload.refunded_on, clock_time(), VIETNAM).timestamp()) if payload.refunded_on else None
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        order = load_order(conn, order_id)
        if order['status'] == 'cancelled':
            event = order['cancellation']
            if event and (event['reason'], event['disposition'], event['refund_at']) == (payload.reason, payload.disposition, refund_at):
                return order
        if order['status'] != 'confirmed' or order['version'] != payload.version:
            raise HTTPException(status_code=409, detail='Đơn đã thay đổi hoặc không thể hủy ở trạng thái hiện tại.')
        if conn.execute(text('''
            SELECT 1 FROM shipment_order_items s JOIN order_items i ON i.id = s.order_item_id WHERE i.order_id = :id LIMIT 1
        '''), {'id': order_id}).scalar():
            raise HTTPException(status_code=409, detail='Đơn đã có lần giao. Hãy xử lý qua luồng giao hoặc hàng hoàn.')
        had_purchases = bool(conn.execute(text('''
            SELECT 1 FROM purchase_allocations a JOIN order_items i ON i.id = a.order_item_id WHERE i.order_id = :id LIMIT 1
        '''), {'id': order_id}).scalar())
        if payload.disposition == 'forfeit' and not had_purchases:
            raise HTTPException(status_code=422, detail='Đơn chưa đặt hàng. Chọn hoàn cọc hoặc khách giữ lại ngoài hệ thống.')
        now = int(time.time())
        conn.execute(text('''
            INSERT INTO order_cancellations (order_id, reason, disposition, amount, cancelled_at, refund_at, had_purchases)
            VALUES (:id, :reason, :disposition, :amount, :now, :refund_at, :had_purchases)
        '''), {'id': order_id, 'reason': payload.reason, 'disposition': payload.disposition,
               'amount': order['received_deposit'] - order['forfeited_deposit'],
               'now': now, 'refund_at': refund_at, 'had_purchases': had_purchases})
        conn.execute(text('''
            UPDATE stock_allocations SET released_at = :now WHERE released_at IS NULL
                AND order_item_id IN (SELECT id FROM order_items WHERE order_id = :id)
        '''), {'id': order_id, 'now': now})
        conn.execute(text("UPDATE orders SET status = 'cancelled', version = version + 1 WHERE id = :id"), {'id': order_id})
        return load_order(conn, order_id)
