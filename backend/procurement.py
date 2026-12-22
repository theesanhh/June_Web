import json
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.auth import AdminDatabase
from backend.inventory import reserved_stock
from backend.orders import Reference

router = APIRouter(prefix='/api/procurement', tags=['procurement'])


class Allocation(BaseModel):
    order_item_id: Reference
    component_position: Annotated[int, Field(strict=True, ge=-1, le=99)]
    quantity: Annotated[int, Field(strict=True, ge=1, le=998001)]


class PurchaseBatch(BaseModel):
    request_id: UUID
    supplier_ref: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ''
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ''
    allocations: Annotated[list[Allocation], Field(min_length=1, max_length=500)]

    @model_validator(mode='after')
    def distinct_allocations(self):
        if len({(item.order_item_id, item.component_position) for item in self.allocations}) != len(self.allocations):
            raise ValueError('Mỗi dòng nhu cầu chỉ được xuất hiện một lần trong đợt đặt.')
        return self


def demand_lines(item: dict) -> list[dict]:
    snapshot = json.loads(item['product_snapshot'])
    set_config = snapshot['set']
    base = {'order_item_id': item['id'], 'order_id': item['order_id']}
    if set_config and set_config['supplier_mode'] == 'components':
        return [base | {'component_position': pos, 'product_id': part['product_id'], 'variant_id': part['variant_id'],
                        'sku': part['sku'], 'name': part['name'], 'kind': 'item',
                        'attributes': [part[key] for key in ('color', 'size', 'style') if part[key]],
                        'required': part['quantity'] * item['quantity']}
                for pos, part in enumerate(set_config['components'])]
    return [base | {'component_position': -1, 'product_id': item['product_id'], 'variant_id': item['variant_id'],
                    'sku': snapshot['sku'], 'name': snapshot['name'], 'attributes': snapshot['attributes'],
                    'kind': 'set' if set_config else 'item', 'required': item['quantity']}]


def order_demands(conn: Connection) -> list[dict]:
    items = conn.execute(text('''
        SELECT i.* FROM order_items i JOIN orders o ON o.id = i.order_id
        WHERE o.status = 'confirmed' AND i.removed_at IS NULL AND i.quantity > i.cancelled_quantity ORDER BY o.confirmed_at, i.id
    ''')).mappings().all()
    purchased = conn.execute(text('''
        SELECT order_item_id, component_position, SUM(quantity) AS placed
        FROM effective_purchase_allocations GROUP BY order_item_id, component_position
    ''')).mappings().all()
    totals = {(item['order_item_id'], item['component_position']): item['placed'] for item in purchased}
    stock = reserved_stock(conn)
    demands = []
    for item in items:
        for line in demand_lines(item):
            placed = totals.get((line['order_item_id'], line['component_position']), 0)
            in_stock = stock.get(item['id'], 0) if line['component_position'] == -1 else 0
            required = line['required'] - item['cancelled_quantity']
            placed = max(0, placed - item['cancelled_quantity'])
            demands.append(line | {'required': required, 'placed': placed, 'stock': in_stock, 'remaining': required - placed - in_stock})
    return demands


def batch_detail(conn: Connection, batch_id: int) -> dict:
    batch = conn.execute(text('''
        SELECT id, supplier_ref, notes, placed_at FROM purchase_batches WHERE id = :id
    '''), {'id': batch_id}).mappings().one_or_none()
    if batch is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy đợt đặt hàng.')
    rows = conn.execute(text('''
        SELECT i.*, a.ordered AS purchased, a.shortage, a.component_position FROM effective_purchase_allocations a
        JOIN order_items i ON i.id = a.order_item_id WHERE a.batch_id = :id ORDER BY i.order_id, i.id, a.component_position
    '''), {'id': batch_id}).mappings().all()
    allocations = []
    for row in rows:
        demand = next(line for line in demand_lines(row) if line['component_position'] == row['component_position'])
        allocations.append(demand | {'quantity': row['purchased'], 'shortage': row['shortage']})
    surplus = conn.execute(text('''
        SELECT s.id, s.product_id, s.variant_id, s.product_snapshot, s.quantity,
            COALESCE((SELECT SUM(l.quantity) FROM stock_lots l WHERE l.surplus_purchase_id = s.id), 0) AS inspected
        FROM purchase_surplus s WHERE s.batch_id = :id ORDER BY s.id
    '''), {'id': batch_id}).mappings().all()
    return dict(batch) | {'allocations': allocations, 'surplus': [dict(row) | {
        'product_snapshot': json.loads(row['product_snapshot']), 'remaining': row['quantity'] - row['inspected'],
    } for row in surplus]}


@router.get('/demand')
def list_demand(engine: AdminDatabase):
    groups: dict[tuple, dict] = {}
    with engine.connect() as conn:
        for line in order_demands(conn):
            key = (line['product_id'], line['variant_id'], line['kind'])
            group = groups.setdefault(key, {field: line[field] for field in ('product_id', 'variant_id', 'sku', 'name', 'attributes', 'kind')}
                                      | {'required': 0, 'placed': 0, 'stock': 0, 'remaining': 0, 'lines': []})
            for field in ('required', 'placed', 'stock', 'remaining'):
                group[field] += line[field]
            if line['remaining']:
                group['lines'].append(line)
    return [group for group in groups.values() if group['remaining'] > 0]


@router.get('/batches')
def list_batches(engine: AdminDatabase, offset: Annotated[int, Query(ge=0)] = 0):
    with engine.connect() as conn:
        rows = conn.execute(text('''
            SELECT b.id, b.supplier_ref, b.notes, b.placed_at,
                COALESCE((SELECT SUM(a.quantity) FROM purchase_allocations a WHERE a.batch_id = b.id), 0)
                + COALESCE((SELECT SUM(s.quantity) FROM purchase_surplus s WHERE s.batch_id = b.id), 0) AS quantity
            FROM purchase_batches b ORDER BY b.id DESC LIMIT 51 OFFSET :offset
        '''), {'offset': offset}).mappings().all()
    return {'items': rows[:50], 'has_more': len(rows) > 50}


@router.get('/batches/{batch_id}')
def get_batch(batch_id: int, engine: AdminDatabase):
    with engine.connect() as conn:
        return batch_detail(conn, batch_id)


@router.post('/batches', status_code=201)
def record_batch(payload: PurchaseBatch, engine: AdminDatabase):
    request_id = str(payload.request_id)
    values = payload.model_dump(mode='json', exclude={'request_id'})
    values['allocations'].sort(key=lambda item: (item['order_item_id'], item['component_position']))
    request_payload = json.dumps(values, ensure_ascii=False)
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        saved = conn.execute(text('SELECT id, request_payload FROM purchase_batches WHERE request_id = :id'),
                             {'id': request_id}).mappings().one_or_none()
        if saved is not None:
            if saved['request_payload'] != request_payload:
                raise HTTPException(status_code=409, detail='Mã yêu cầu đã được dùng cho đợt đặt khác.')
            return batch_detail(conn, saved['id'])

        remaining = {(item['order_item_id'], item['component_position']): item['remaining'] for item in order_demands(conn)}
        for allocation in payload.allocations:
            if allocation.quantity > remaining.get((allocation.order_item_id, allocation.component_position), 0):
                raise HTTPException(status_code=409, detail='Số lượng đặt vượt nhu cầu còn lại. Hãy tải lại danh sách.')
        result = conn.execute(text('''
            INSERT INTO purchase_batches (request_id, request_payload, supplier_ref, notes, placed_at)
            VALUES (:request_id, :request_payload, :supplier_ref, :notes, :placed_at)
        '''), {'request_id': request_id, 'request_payload': request_payload, 'supplier_ref': payload.supplier_ref,
               'notes': payload.notes, 'placed_at': int(time.time())})
        batch_id = result.lastrowid
        conn.execute(text('''
            INSERT INTO purchase_allocations (batch_id, order_item_id, component_position, quantity)
            VALUES (:batch_id, :order_item_id, :component_position, :quantity)
        '''), [item.model_dump() | {'batch_id': batch_id} for item in payload.allocations])
        return batch_detail(conn, batch_id)
