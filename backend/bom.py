import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy import text

from backend.auth import AuthDatabase, require_admin
from backend.customers import record_change
from backend.orders import Reference
from backend.shipping import shipment_detail

router = APIRouter(prefix='/api/shipments', tags=['transport'], dependencies=[Depends(require_admin)])


class BomDecision(BaseModel):
    customer_id: Reference
    counted: bool
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ''


@router.put('/{shipment_id}/bom')
def decide_bom(shipment_id: int, payload: BomDecision, engine: AuthDatabase):
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        shipment = shipment_detail(conn, shipment_id)
        if shipment['status'] not in {'failed', 'returned'}:
            raise HTTPException(status_code=409, detail='Chỉ lưu quyết định bom cho lần giao thất bại hoặc đã hoàn.')
        if payload.counted and shipment['failure_source'] == 'carrier':
            raise HTTPException(status_code=422, detail='Lần giao ghi nhận lỗi do hãng vận chuyển nên không tính vào số lần bom của khách.')
        if payload.customer_id not in {customer['id'] for customer in shipment['buyers']}:
            raise HTTPException(status_code=422, detail='Khách được chọn không thuộc lần giao này.')
        previous = shipment['bom']
        if previous and (previous['customer_id'], previous['counted'], previous['notes']) == (
            payload.customer_id, payload.counted, payload.notes,
        ):
            return shipment
        conn.execute(text('''
            INSERT INTO customer_bom_records (shipment_id, customer_id, counted, notes, decided_at)
            VALUES (:shipment_id, :customer_id, :counted, :notes, :time)
            ON CONFLICT(shipment_id) DO UPDATE SET customer_id = excluded.customer_id, counted = excluded.counted,
                notes = excluded.notes, decided_at = excluded.decided_at
        '''), payload.model_dump() | {'shipment_id': shipment_id, 'time': int(time.time())})
        if previous and previous['customer_id'] != payload.customer_id:
            record_change(conn, previous['customer_id'], 'bom_changed', {'shipment_id': shipment_id, 'counted': False})
        record_change(conn, payload.customer_id, 'bom_changed', {'shipment_id': shipment_id, 'counted': payload.counted, 'notes': payload.notes})
        return shipment_detail(conn, shipment_id)
