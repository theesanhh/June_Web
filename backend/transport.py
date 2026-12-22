import time
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from backend.auth import AdminDatabase
from backend.deposit_exemptions import renew_current_exemptions
from backend.set_fulfillment import order_fully_delivered
from backend.shipping import shipment_detail

router = APIRouter(prefix='/api/shipments/{shipment_id}', tags=['transport'])


class Handover(BaseModel):
    carrier: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    tracking_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Failure(BaseModel):
    source: Literal['customer', 'carrier', 'other']
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ''


def transition(conn: Connection, shipment_id: int, old_status: str, new_status: str) -> dict:
    conn.exec_driver_sql('BEGIN IMMEDIATE')
    shipment = shipment_detail(conn, shipment_id)
    if shipment['status'] not in {old_status, new_status}:
        raise HTTPException(status_code=409, detail='Trạng thái hiện tại chưa cho phép thao tác này.')
    return shipment


@router.post('/service-completed')
def complete_service(shipment_id: int, engine: AdminDatabase):
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        shipment = shipment_detail(conn, shipment_id)
        if shipment['status'] not in {'picking', 'packed'}:
            raise HTTPException(status_code=409, detail='Lần giao đã qua bước kiểm tra dịch vụ ngoài.')
        conn.execute(text('UPDATE shipments SET service_pending = 0 WHERE id = :id'), {'id': shipment_id})
        return shipment_detail(conn, shipment_id)


@router.post('/dispatch')
def dispatch(shipment_id: int, payload: Handover, engine: AdminDatabase):
    try:
        with engine.begin() as conn:
            shipment = transition(conn, shipment_id, 'packed', 'dispatched')
            if shipment['status'] == 'dispatched':
                if shipment['carrier'] == payload.carrier and shipment['tracking_code'] == payload.tracking_code:
                    return shipment
                raise HTTPException(status_code=409, detail='Lần giao đã dùng mã vận đơn khác.')
            if shipment['service_pending']:
                raise HTTPException(status_code=409, detail='Phải hoàn thành dịch vụ ngoài trước khi bàn giao.')
            if shipment['tracking_code'] and (shipment['carrier'], shipment['tracking_code']) != (payload.carrier, payload.tracking_code):
                raise HTTPException(status_code=409, detail='Thông tin bàn giao phải khớp mã vận đơn đã lưu từ Excel.')
            conn.execute(text('''
                UPDATE shipments SET status = 'dispatched', carrier = :carrier, tracking_code = :tracking_code,
                    dispatched_at = :now WHERE id = :id
            '''), payload.model_dump() | {'id': shipment_id, 'now': int(time.time())})
            return shipment_detail(conn, shipment_id)
    except IntegrityError as error:
        raise HTTPException(status_code=409, detail='Hãng vận chuyển và mã vận đơn này đã dùng cho lần giao khác.') from error


@router.post('/delivered')
def delivered(shipment_id: int, engine: AdminDatabase):
    with engine.begin() as conn:
        shipment = transition(conn, shipment_id, 'dispatched', 'delivered')
        if shipment['status'] == 'delivered':
            return shipment
        now = int(time.time())
        conn.execute(text("UPDATE shipments SET status = 'delivered', delivered_at = :now WHERE id = :id"),
                     {'id': shipment_id, 'now': now})
        orders = conn.execute(text('''
            SELECT DISTINCT i.order_id FROM shipment_order_items s JOIN order_items i ON i.id = s.order_item_id
            WHERE s.shipment_id = :id
        '''), {'id': shipment_id}).scalars().all()
        completed = [{'id': order_id} for order_id in orders if order_fully_delivered(conn, order_id)]
        if completed:
            conn.execute(text("UPDATE orders SET status = 'completed', version = version + 1 WHERE id = :id AND status = 'confirmed'"),
                         completed)
        renew_current_exemptions(conn, shipment_id, now)
        return shipment_detail(conn, shipment_id)


@router.post('/failed')
def failed(shipment_id: int, payload: Failure, engine: AdminDatabase):
    with engine.begin() as conn:
        shipment = transition(conn, shipment_id, 'dispatched', 'failed')
        if shipment['status'] == 'failed':
            if shipment['failure_source'] == payload.source and shipment['failure_notes'] == payload.notes:
                return shipment
            raise HTTPException(status_code=409, detail='Đã ghi nhận một kết quả giao thất bại khác.')
        conn.execute(text('''
            UPDATE shipments SET status = 'failed', failure_source = :source, failure_notes = :notes, failed_at = :now WHERE id = :id
        '''), payload.model_dump() | {'id': shipment_id, 'now': int(time.time())})
        return shipment_detail(conn, shipment_id)


@router.post('/returned')
def returned(shipment_id: int, engine: AdminDatabase):
    with engine.begin() as conn:
        shipment = transition(conn, shipment_id, 'failed', 'returned')
        if shipment['status'] == 'returned':
            return shipment
        conn.execute(text("UPDATE shipments SET status = 'returned', returned_at = :now WHERE id = :id"),
                     {'id': shipment_id, 'now': int(time.time())})
        return shipment_detail(conn, shipment_id)
