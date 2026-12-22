import json
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import text

from backend.auth import AuthDatabase, require_admin
from backend.orders import Reference, snapshot_item
from backend.procurement import batch_detail

router = APIRouter(prefix='/api/procurement', tags=['procurement'], dependencies=[Depends(require_admin)])


class SurplusLine(BaseModel):
    product_id: Reference
    variant_id: Reference | None = None
    quantity: Annotated[int, Field(strict=True, ge=1, le=99999)]


class SurplusBatch(BaseModel):
    request_id: UUID
    supplier_ref: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ''
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ''
    items: Annotated[list[SurplusLine], Field(min_length=1, max_length=100)]

    @model_validator(mode='after')
    def distinct_lines(self):
        if len({(item.product_id, item.variant_id) for item in self.items}) != len(self.items):
            raise ValueError('Gộp số lượng của cùng sản phẩm và biến thể vào một dòng.')
        return self


@router.post('/batches/surplus', status_code=201)
def place_surplus(payload: SurplusBatch, engine: AuthDatabase):
    values = payload.model_dump(exclude={'request_id'})
    items = values['items']
    items.sort(key=lambda row: (row['product_id'], row['variant_id'] or 0))
    encoded = json.dumps(values | {'kind': 'surplus'}, ensure_ascii=False)
    key = str(payload.request_id)
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        previous = conn.execute(text('SELECT id, request_payload FROM purchase_batches WHERE request_id = :key'),
                                {'key': key}).mappings().one_or_none()
        if previous:
            if previous['request_payload'] != encoded:
                raise HTTPException(status_code=409, detail='Mã yêu cầu đã dùng cho một đợt đặt khác.')
            return batch_detail(conn, previous['id'])
        for item in items:
            snapshot = snapshot_item(conn, item)
            if snapshot['set'] is not None:
                raise HTTPException(status_code=422, detail='Đặt dư từng thành phần riêng lẻ của set để kiểm kho theo từng món.')
            item['snapshot'] = json.dumps(snapshot, ensure_ascii=False)
        batch = conn.execute(text('''
            INSERT INTO purchase_batches (request_id, request_payload, supplier_ref, notes, placed_at)
            VALUES (:key, :payload, :supplier_ref, :notes, :time)
        '''), values | {'key': key, 'payload': encoded, 'time': int(time.time())})
        batch_id = batch.lastrowid
        conn.execute(text('''
            INSERT INTO purchase_surplus (batch_id, product_id, variant_id, product_snapshot, quantity)
            VALUES (:batch, :product_id, :variant_id, :snapshot, :quantity)
        '''), [item | {'batch': batch_id} for item in items])
        return batch_detail(conn, batch_id)
