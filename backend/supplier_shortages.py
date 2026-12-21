import json
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.auth import AuthDatabase, require_admin
from backend.procurement import Allocation
from backend.receiving import expected_receipts

router = APIRouter(prefix='/api/procurement/batches/{batch_id}/shortages', tags=['procurement'], dependencies=[Depends(require_admin)])


class ShortageInput(Allocation):
    request_id: UUID
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


def list_events(conn: Connection, batch_id: int) -> list:
    return conn.execute(text('''
        SELECT s.id, s.order_item_id, s.component_position, s.quantity, s.reason, s.recorded_at, i.order_id
        FROM supplier_shortages s JOIN order_items i ON i.id = s.order_item_id WHERE s.batch_id = :id ORDER BY s.id DESC
    '''), {'id': batch_id}).mappings().all()


@router.get('')
def list_shortages(batch_id: int, engine: AuthDatabase):
    with engine.connect() as conn:
        return list_events(conn, batch_id)


@router.post('', status_code=201)
def confirm_shortage(batch_id: int, payload: ShortageInput, engine: AuthDatabase):
    values = payload.model_dump(exclude={'request_id'}) | {'batch': batch_id, 'key': str(payload.request_id)}
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        previous = conn.execute(text('''
            SELECT batch_id, order_item_id, component_position, quantity, reason FROM supplier_shortages WHERE request_id = :key
        '''), values).one_or_none()
        if previous:
            if tuple(previous) != (batch_id, payload.order_item_id, payload.component_position, payload.quantity, payload.reason):
                raise HTTPException(status_code=409, detail='Mã yêu cầu đã dùng cho xác nhận thiếu hàng khác.')
            return list_events(conn, batch_id)
        targets = [item for item in expected_receipts(conn, batch_id) if item['order_item_id'] == payload.order_item_id
                   and item['purchase_position'] == payload.component_position]
        if not targets:
            raise HTTPException(status_code=404, detail='Không tìm thấy dòng đã đặt trong đợt này.')
        possible = min(item['remaining'] for item in targets)
        if len(targets) > 1 or targets[0]['received_position'] >= 0:
            snapshot = conn.execute(text('SELECT product_snapshot FROM order_items WHERE id = :order_item_id'), values).scalar_one()
            config = json.loads(snapshot)['set']
            possible = min(item['remaining'] // config['components'][item['received_position']]['quantity'] for item in targets)
        if payload.quantity > possible:
            raise HTTPException(status_code=409, detail='Số lượng nhà cung cấp hủy vượt phần hàng chưa thực nhận.')
        conn.execute(text('''
            INSERT INTO supplier_shortages (batch_id, order_item_id, component_position, quantity, reason, recorded_at, request_id)
            VALUES (:batch, :order_item_id, :component_position, :quantity, :reason, :time, :key)
        '''), values | {'time': int(time.time())})
        return list_events(conn, batch_id)
