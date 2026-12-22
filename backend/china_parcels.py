from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.auth import AuthDatabase, require_admin
from backend.orders import Reference

router = APIRouter(prefix='/api/procurement/parcels', tags=['procurement'], dependencies=[Depends(require_admin)])
FIELDS = 'id, code, first_received_at, weight_grams, notes, version'


class ParcelUpdate(BaseModel):
    version: Reference
    weight_grams: Annotated[int, Field(strict=True, ge=1, le=100_000_000)] | None
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ''


def parcel_detail(conn: Connection, parcel_id: int) -> dict:
    record = conn.execute(text(f'SELECT {FIELDS} FROM china_parcels WHERE id = :id'),
                          {'id': parcel_id}).mappings().one_or_none()
    if record is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy kiện Trung Quốc.')
    receipts = conn.execute(text('''
        SELECT r.id, r.batch_id, r.received_at, r.notes, SUM(l.good) AS good, SUM(l.damaged) AS damaged
        FROM goods_receipts r JOIN goods_receipt_lines l ON l.receipt_id = r.id
        WHERE r.parcel_code = :code COLLATE NOCASE GROUP BY r.id ORDER BY r.received_at, r.id
    '''), record).mappings().all()
    return dict(record) | {'receipts': receipts}


@router.get('')
def list_parcels(engine: AuthDatabase, q: Annotated[str, Query(max_length=200)] = '',
                 offset: Annotated[int, Query(ge=0)] = 0):
    with engine.connect() as conn:
        parcels = conn.execute(text('''
            SELECT p.id, p.code, p.first_received_at, p.weight_grams,
                (SELECT COUNT(DISTINCT batch_id) FROM goods_receipts r WHERE r.parcel_code = p.code COLLATE NOCASE) AS batches
            FROM china_parcels p WHERE instr(lower(p.code), lower(:query)) > 0
            ORDER BY p.first_received_at DESC, p.id DESC LIMIT 51 OFFSET :offset
        '''), {'query': q.strip(), 'offset': offset}).mappings().all()
    return {'items': parcels[:50], 'has_more': len(parcels) > 50}


@router.get('/{parcel_id}')
def get_parcel(parcel_id: int, engine: AuthDatabase):
    with engine.connect() as conn:
        return parcel_detail(conn, parcel_id)


@router.put('/{parcel_id}')
def update_parcel(parcel_id: int, payload: ParcelUpdate, engine: AuthDatabase):
    with engine.begin() as conn:
        result = conn.execute(text('''
            UPDATE china_parcels SET weight_grams = :weight_grams, notes = :notes, version = version + 1
            WHERE id = :id AND version = :version
        '''), payload.model_dump() | {'id': parcel_id})
        parcel = parcel_detail(conn, parcel_id)
        if result.rowcount != 1:
            raise HTTPException(status_code=409, detail='Kiện đã được cập nhật. Tải lại trước khi sửa.')
        return parcel
