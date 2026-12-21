import json
from datetime import date, datetime, time, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.auth import AdminDatabase
from backend.catalog import Amount
from backend.orders import Reference, VIETNAM
from backend.settings import MAX_VND

router = APIRouter(prefix='/api/finance', tags=['finance'])


class SettlementInput(BaseModel):
    request_id: UUID
    shipment_ids: Annotated[list[Reference], Field(min_length=1, max_length=500)]
    received: Amount
    received_on: date
    confirm_difference: bool = False
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ''


def local_midnight(day: date) -> int:
    return int(datetime.combine(day, time(), VIETNAM).timestamp())


def settlement_detail(conn: Connection, settlement_id: int) -> dict:
    row = conn.execute(text('''
        SELECT id, carrier, expected, received, received - expected AS difference, received_at, notes
        FROM cod_settlements WHERE id = :id
    '''), {'id': settlement_id}).mappings().one()
    shipments = conn.execute(text('''
        SELECT h.id, h.tracking_code, json_extract(h.amounts, '$.cod') AS cod
        FROM cod_settlement_shipments s JOIN shipments h ON h.id = s.shipment_id
        WHERE s.settlement_id = :id ORDER BY h.id
    '''), {'id': settlement_id}).mappings().all()
    return dict(row) | {'shipments': shipments}


@router.get('/cod/outstanding')
def outstanding(engine: AdminDatabase):
    with engine.connect() as conn:
        rows = conn.execute(text('''
            SELECT h.id, carrier, tracking_code, delivered_at, json_extract(amounts, '$.cod') AS cod FROM shipments h
            WHERE h.status = 'delivered' AND json_extract(h.amounts, '$.cod') > 0
              AND NOT EXISTS (SELECT 1 FROM cod_settlement_shipments s WHERE s.shipment_id = h.id)
            ORDER BY delivered_at, id
        ''')).mappings().all()
    return rows


@router.get('/cod/settlements')
def list_settlements(engine: AdminDatabase, offset: Annotated[int, Query(ge=0)] = 0):
    with engine.connect() as conn:
        rows = conn.execute(text('''
            SELECT id, carrier, expected, received, received - expected AS difference, received_at, notes
            FROM cod_settlements ORDER BY received_at DESC, id DESC LIMIT 51 OFFSET :offset
        '''), {'offset': offset}).mappings().all()
    return {'items': rows[:50], 'has_more': len(rows) > 50}


@router.post('/cod/settlements', status_code=201)
def settle_cod(payload: SettlementInput, engine: AdminDatabase):
    if payload.received_on > datetime.now(VIETNAM).date() or len(set(payload.shipment_ids)) != len(payload.shipment_ids):
        raise HTTPException(status_code=422, detail='Kiểm tra ngày nhận COD và danh sách vận đơn đã chọn.')
    sorted_ids = sorted(payload.shipment_ids)
    values = payload.model_dump(mode='json', exclude={'request_id'}) | {'shipment_ids': sorted_ids}
    fingerprint = json.dumps(values, ensure_ascii=False)
    request_id = str(payload.request_id)
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        previous = conn.execute(text('SELECT id, request_payload FROM cod_settlements WHERE request_id = :key'),
                                {'key': request_id}).mappings().one_or_none()
        if previous:
            if previous['request_payload'] != fingerprint:
                raise HTTPException(status_code=409, detail='Mã yêu cầu đã dùng cho đợt đối soát khác.')
            return settlement_detail(conn, previous['id'])
        shipments = conn.execute(text('''
            SELECT h.id, h.carrier, h.delivered_at, json_extract(h.amounts, '$.cod') AS cod
            FROM shipments h WHERE h.id IN (SELECT value FROM json_each(:ids)) AND h.status = 'delivered'
              AND json_extract(h.amounts, '$.cod') > 0
              AND NOT EXISTS (SELECT 1 FROM cod_settlement_shipments s WHERE s.shipment_id = h.id)
        '''), {'ids': json.dumps(sorted_ids)}).mappings().all()
        if len(shipments) != len(sorted_ids):
            raise HTTPException(status_code=409, detail='Có lần giao chưa nhận hàng, không thu COD hoặc đã đối soát.')
        carriers = {item['carrier'].casefold() for item in shipments}
        if len(carriers) != 1:
            raise HTTPException(status_code=422, detail='Một đợt đối soát chỉ gồm vận đơn của cùng hãng.')
        if any(datetime.fromtimestamp(item['delivered_at'], VIETNAM).date() > payload.received_on for item in shipments):
            raise HTTPException(status_code=422, detail='Ngày nhận COD phải từ ngày giao thành công trở đi.')
        expected = sum(item['cod'] for item in shipments)
        if expected > MAX_VND:
            raise HTTPException(status_code=422, detail='Tổng COD vượt giới hạn lưu trữ.')
        if expected != payload.received and not payload.confirm_difference:
            raise HTTPException(status_code=422, detail='Cần xác nhận chênh lệch giữa COD dự kiến và số tiền thực nhận.')
        result = conn.execute(text('''
            INSERT INTO cod_settlements (request_id, request_payload, carrier, expected, received, received_at, notes)
            VALUES (:key, :payload, :carrier, :expected, :received, :time, :notes)
        '''), {'key': request_id, 'payload': fingerprint, 'carrier': shipments[0]['carrier'], 'expected': expected,
               'received': payload.received, 'time': local_midnight(payload.received_on), 'notes': payload.notes})
        conn.execute(text('INSERT INTO cod_settlement_shipments (shipment_id, settlement_id) VALUES (:id, :settlement)'),
                     [{'id': shipment, 'settlement': result.lastrowid} for shipment in sorted_ids])
        return settlement_detail(conn, result.lastrowid)


@router.get('/summary')
def summary(engine: AdminDatabase, start: date | None = None, end: date | None = None):
    end = end or datetime.now(VIETNAM).date()
    start = start or date.fromordinal(max(1, end.toordinal() - 6))
    if start > end or end == date.max:
        raise HTTPException(status_code=422, detail='Khoảng ngày báo cáo không hợp lệ.')
    period = {'start': local_midnight(start), 'end': local_midnight(end + timedelta(days=1))}
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN')
        revenue = conn.execute(text('''
            SELECT COALESCE(SUM(json_extract(amounts, '$.goods') - json_extract(amounts, '$.line_discount')
                - json_extract(amounts, '$.order_discount')), 0) FROM shipments
            WHERE status = 'delivered' AND delivered_at >= :start AND delivered_at < :end
        '''), period).scalar_one()
        deposited = conn.execute(text('''
            SELECT COALESCE(SUM(amount), 0) FROM order_payments WHERE recorded_at >= :start AND recorded_at < :end
        '''), period).scalar_one()
        paid_cod = conn.execute(text('''
            SELECT COALESCE(SUM(received), 0) FROM cod_settlements WHERE received_at >= :start AND received_at < :end
        '''), period).scalar_one()
        refunds = conn.execute(text('''
            SELECT COALESCE(SUM(amount), 0) FROM order_cancellations WHERE refund_at >= :start AND refund_at < :end
        '''), period).scalar_one()
        pending_cod = conn.execute(text('''
            SELECT COALESCE(SUM(json_extract(h.amounts, '$.cod')), 0) FROM shipments h
            WHERE h.status = 'delivered' AND NOT EXISTS (SELECT 1 FROM cod_settlement_shipments s WHERE s.shipment_id = h.id)
        ''')).scalar_one()
    return {'start': start, 'end': end, 'merchandise_revenue': revenue, 'deposited': deposited, 'paid_cod': paid_cod,
            'cash_in': deposited + paid_cod, 'pending_cod': pending_cod, 'refunds': refunds,
            'net_cash': deposited + paid_cod - refunds}
