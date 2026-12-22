import json
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.auth import AdminDatabase
from backend.orders import Reference
from backend.procurement import demand_lines

router = APIRouter(prefix='/api/procurement/batches/{batch_id}/receipts', tags=['receiving'])
Position = Annotated[int, Field(strict=True, ge=-1, le=99)]
Quantity = Annotated[int, Field(strict=True, ge=0, le=998001)]


class ReceiptLine(BaseModel):
    order_item_id: Reference
    purchase_position: Position
    received_position: Position
    good: Quantity
    damaged: Quantity = 0

    @model_validator(mode='after')
    def nonempty(self):
        if self.good + self.damaged == 0:
            raise ValueError('Nhập số lượng hàng tốt hoặc hàng lỗi đã nhận.')
        return self


class ReceiptInput(BaseModel):
    request_id: UUID
    parcel_code: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ''
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ''
    lines: Annotated[list[ReceiptLine], Field(min_length=1, max_length=500)]

    @model_validator(mode='after')
    def distinct_lines(self):
        if len({target_key(item.model_dump()) for item in self.lines}) != len(self.lines):
            raise ValueError('Mỗi thành phần chỉ được ghi một lần trong phiếu nhận.')
        return self


def target_key(item) -> tuple[int, int, int]:
    return item['order_item_id'], item['purchase_position'], item['received_position']


def expected_receipts(conn: Connection, batch_id: int) -> list[dict]:
    allocations = conn.execute(text('''
        SELECT i.*, a.quantity AS placed, a.component_position AS purchase_position
        FROM effective_purchase_allocations a JOIN order_items i ON i.id = a.order_item_id
        WHERE a.batch_id = :id ORDER BY i.order_id, i.id, a.component_position
    '''), {'id': batch_id}).mappings().all()
    if not allocations:
        raise HTTPException(status_code=404, detail='Không tìm thấy đợt đặt hàng.')
    totals = conn.execute(text('''
        SELECT l.order_item_id, l.purchase_position, l.received_position, SUM(l.good) AS good, SUM(l.damaged) AS damaged
        FROM goods_receipt_lines l JOIN goods_receipts r ON r.id = l.receipt_id
        WHERE r.batch_id = :id GROUP BY l.order_item_id, l.purchase_position, l.received_position
    '''), {'id': batch_id}).mappings().all()
    received = {target_key(item): (item['good'], item['damaged']) for item in totals}
    targets = []
    for allocation in allocations:
        position = allocation['purchase_position']
        demand = next(item for item in demand_lines(allocation) if item['component_position'] == position)
        base = {'order_item_id': allocation['id'], 'order_id': allocation['order_id'], 'purchase_position': position}
        if demand['kind'] == 'set':
            config = json.loads(allocation['product_snapshot'])['set']
            parts = [base | {'received_position': idx, 'sku': part['sku'], 'name': part['name'],
                             'attributes': [part[key] for key in ('color', 'size', 'style') if part[key]],
                             'expected': allocation['placed'] * part['quantity']}
                     for idx, part in enumerate(config['components'])]
        else:
            parts = [base | {'received_position': -1, 'sku': demand['sku'], 'name': demand['name'],
                             'attributes': demand['attributes'], 'expected': allocation['placed']}]
        for part in parts:
            good, damaged = received.get(target_key(part), (0, 0))
            targets.append(part | {'good': good, 'damaged': damaged, 'remaining': part['expected'] - good - damaged})
    return targets


@router.get('')
def get_receipts(batch_id: int, engine: AdminDatabase):
    with engine.connect() as conn:
        targets = expected_receipts(conn, batch_id)
        history = conn.execute(text('''
            SELECT r.id, r.parcel_code, r.notes, r.received_at, SUM(l.good) AS good, SUM(l.damaged) AS damaged
            FROM goods_receipts r JOIN goods_receipt_lines l ON l.receipt_id = r.id
            WHERE r.batch_id = :id GROUP BY r.id ORDER BY r.id DESC
        '''), {'id': batch_id}).mappings().all()
    return {'targets': targets, 'history': history}


@router.post('', status_code=201)
def record_receipt(batch_id: int, payload: ReceiptInput, engine: AdminDatabase):
    values = payload.model_dump(exclude={'request_id'})
    values['lines'].sort(key=target_key)
    fingerprint = json.dumps(values, ensure_ascii=False)
    request_id = str(payload.request_id)
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        previous = conn.execute(text('SELECT id, batch_id, request_payload FROM goods_receipts WHERE request_id = :key'),
                                {'key': request_id}).mappings().one_or_none()
        if previous:
            if previous['batch_id'] != batch_id or previous['request_payload'] != fingerprint:
                raise HTTPException(status_code=409, detail='Mã yêu cầu đã được dùng cho phiếu nhận khác.')
            return {'id': previous['id']}
        expected = {target_key(item): item['remaining'] for item in expected_receipts(conn, batch_id)}
        for item in values['lines']:
            if item['good'] + item['damaged'] > expected.get(target_key(item), 0):
                raise HTTPException(status_code=409, detail='Số lượng nhận vượt số còn chờ. Hãy kiểm lại hàng và tải lại.')
        now = int(time.time())
        if payload.parcel_code:
            conn.execute(text('''
                INSERT INTO china_parcels (code, first_received_at) VALUES (:code, :time) ON CONFLICT(code) DO NOTHING
            '''), {'code': payload.parcel_code, 'time': now})
        result = conn.execute(text('''
            INSERT INTO goods_receipts (batch_id, request_id, request_payload, parcel_code, notes, received_at)
            VALUES (:batch, :key, :payload, :parcel, :notes, :time)
        '''), {'batch': batch_id, 'key': request_id, 'payload': fingerprint, 'parcel': payload.parcel_code,
               'notes': payload.notes, 'time': now})
        receipt_id = result.lastrowid
        conn.execute(text('''
            INSERT INTO goods_receipt_lines (receipt_id, order_item_id, purchase_position, received_position, good, damaged)
            VALUES (:receipt_id, :order_item_id, :purchase_position, :received_position, :good, :damaged)
        '''), [item | {'receipt_id': receipt_id} for item in values['lines']])
        return {'id': receipt_id}
