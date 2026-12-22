import json
import time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.auth import AdminDatabase
from backend.cancelled_stock import enforce_cancelled_source
from backend.catalog import Amount, find_product
from backend.orders import Reference
from backend.variants import find_variant

router = APIRouter(prefix='/api/inventory', tags=['inventory'])
StockQuantity = Annotated[int, Field(strict=True, gt=0, le=99999)]


class LotInput(BaseModel):
    request_id: UUID
    product_id: Reference
    variant_id: Reference | None = None
    returned_shipment_id: Reference | None = None
    cancelled_order_id: Reference | None = None
    surplus_purchase_id: Reference | None = None
    source: Literal['surplus', 'cancelled', 'returned', 'other']
    condition: Literal['normal', 'sale', 'damaged']
    quantity: StockQuantity
    resale_price: Amount | None = None
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ''
    inspected: Literal[True]

    @model_validator(mode='after')
    def valid_source_and_price(self):
        if (self.source == 'returned') != (self.returned_shipment_id is not None):
            raise ValueError('Hàng hoàn phải kèm mã lần giao đã hoàn về.')
        if (self.source == 'cancelled') != (self.cancelled_order_id is not None):
            raise ValueError('Hàng khách hủy phải kèm mã đơn đã hủy.')
        if self.surplus_purchase_id is not None and self.source != 'surplus':
            raise ValueError('Chỉ hàng đặt dư mới có mã dòng đặt dư.')
        if self.condition == 'damaged' and self.resale_price is not None:
            raise ValueError('Hàng hỏng không có giá bán lại.')
        if self.condition != 'damaged' and self.resale_price is None:
            raise ValueError('Nhập giá bán lại cho hàng có thể bán.')
        return self


class ReserveInput(BaseModel):
    request_id: UUID
    order_item_id: Reference
    quantity: StockQuantity


def reserved_stock(conn: Connection) -> dict[int, int]:
    return dict(conn.execute(text('''
        SELECT order_item_id, SUM(quantity) FROM stock_allocations WHERE released_at IS NULL GROUP BY order_item_id
    ''')).tuples().all())


LOT_BALANCES = '''
        SELECT l.id, l.product_id, l.variant_id, l.source, l.condition, l.quantity, l.resale_price, l.notes, l.received_at,
               l.returned_shipment_id, l.cancelled_order_id, l.surplus_purchase_id, p.sku, p.name, v.color, v.size, v.style,
               l.quantity - COALESCE((SELECT SUM(a.quantity) FROM stock_allocations a
                                      WHERE a.lot_id = l.id AND a.released_at IS NULL), 0) AS remaining
        FROM stock_lots l JOIN products p ON p.id = l.product_id LEFT JOIN product_variants v ON v.id = l.variant_id
'''


def lot_balances(conn: Connection, criteria: Literal['one', 'page', 'all'], **parameters):
    query = {
        'one': 'WHERE l.id = :id',
        'page': 'ORDER BY l.id DESC LIMIT 51 OFFSET :offset',
        'all': 'ORDER BY l.id DESC',
    }[criteria]
    with conn.execute(text(LOT_BALANCES + query), parameters) as result:
        for row in result.mappings():
            yield dict(row) | {'available': row['remaining'] if row['condition'] != 'damaged' else 0}


def lot_detail(conn: Connection, lot_id: int) -> dict:
    rows = list(lot_balances(conn, 'one', id=lot_id))
    if not rows:
        raise HTTPException(status_code=404, detail='Không tìm thấy lô hàng trong kho.')
    return rows[0]


@router.get('')
def list_lots(engine: AdminDatabase, offset: Annotated[int, Query(ge=0)] = 0):
    with engine.connect() as conn:
        rows = list(lot_balances(conn, 'page', offset=offset))
        return {'items': rows[:50], 'has_more': len(rows) > 50}


@router.post('', status_code=201)
def receive_stock(payload: LotInput, engine: AdminDatabase):
    values = payload.model_dump(exclude={'request_id', 'inspected'})
    optional_references = {'cancelled_order_id', 'surplus_purchase_id'}
    fingerprint = json.dumps({key: value for key, value in values.items() if key not in optional_references or value is not None},
                             ensure_ascii=False)
    request_id = str(payload.request_id)
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        previous = conn.execute(text('SELECT id, request_payload FROM stock_lots WHERE request_id = :key'),
                                {'key': request_id}).mappings().one_or_none()
        if previous:
            if previous['request_payload'] != fingerprint:
                raise HTTPException(status_code=409, detail='Mã yêu cầu đã dùng cho lô hàng khác.')
            return lot_detail(conn, previous['id'])
        product = find_product(conn, payload.product_id)
        if payload.variant_id is not None:
            find_variant(conn, payload.product_id, payload.variant_id, product['sale_price'])
        if payload.returned_shipment_id is not None:
            returned = conn.execute(text('''
                SELECT COALESCE(SUM(s.quantity), 0) FROM shipment_items s JOIN shipments h ON h.id = s.shipment_id
                JOIN order_items i ON i.id = s.order_item_id WHERE h.id = :returned_shipment_id AND h.status = 'returned'
                    AND i.product_id = :product_id AND i.variant_id IS :variant_id
            '''), values).scalar_one()
            returned += conn.execute(text('''
                SELECT COALESCE(SUM(p.quantity), 0) FROM shipment_item_parts p JOIN shipments h ON h.id = p.shipment_id
                JOIN order_items i ON i.id = p.order_item_id WHERE h.id = :returned_shipment_id AND h.status = 'returned'
                AND json_extract(i.product_snapshot, '$.set.components[' || p.component_position || '].product_id') = :product_id
                AND json_extract(i.product_snapshot, '$.set.components[' || p.component_position || '].variant_id') IS :variant_id
            '''), values).scalar_one()
            checked = conn.execute(text('''
                SELECT COALESCE(SUM(quantity), 0) FROM stock_lots WHERE returned_shipment_id = :returned_shipment_id
                    AND product_id = :product_id AND variant_id IS :variant_id
            '''), values).scalar_one()
            if returned - checked < payload.quantity:
                raise HTTPException(status_code=409, detail='Số lượng nhập vượt hàng đã hoàn về và chưa kiểm của lần giao này.')
        if payload.cancelled_order_id is not None:
            enforce_cancelled_source(conn, values, payload.quantity)
        if payload.surplus_purchase_id is not None:
            surplus = conn.execute(text('''
                SELECT s.quantity - COALESCE((SELECT SUM(l.quantity) FROM stock_lots l WHERE l.surplus_purchase_id = s.id), 0)
                FROM purchase_surplus s WHERE s.id = :surplus_purchase_id AND s.product_id = :product_id AND s.variant_id IS :variant_id
            '''), values).scalar_one_or_none()
            if surplus is None or payload.quantity > surplus:
                raise HTTPException(status_code=409, detail='Mã đặt dư không khớp sản phẩm hoặc số nhận vượt phần chưa nhập kho.')
        result = conn.execute(text('''
            INSERT INTO stock_lots (product_id, variant_id, returned_shipment_id, cancelled_order_id, surplus_purchase_id, source, condition, quantity,
                                    resale_price, notes, received_at, request_id, request_payload)
            VALUES (:product_id, :variant_id, :returned_shipment_id, :cancelled_order_id, :surplus_purchase_id, :source, :condition, :quantity,
                    :resale_price, :notes, :time, :key, :payload)
        '''), values | {'time': int(time.time()), 'key': request_id, 'payload': fingerprint})
        return lot_detail(conn, result.lastrowid)


@router.get('/{lot_id}/candidates')
def reserve_candidates(lot_id: int, engine: AdminDatabase):
    with engine.connect() as conn:
        lot = lot_detail(conn, lot_id)
        if not lot['available']:
            return []
        rows = conn.execute(text('''
            SELECT i.id, i.order_id, c.name, c.instagram, i.quantity - MAX(i.cancelled_quantity, COALESCE((
                SELECT SUM(a.quantity) FROM effective_purchase_allocations a WHERE a.order_item_id = i.id
            ), 0)) - COALESCE((SELECT SUM(a.quantity) FROM stock_allocations a
                              WHERE a.order_item_id = i.id AND a.released_at IS NULL), 0) AS remaining
            FROM order_items i JOIN orders o ON o.id = i.order_id JOIN customers c ON c.id = o.customer_id
            WHERE o.status = 'confirmed' AND i.removed_at IS NULL AND i.product_id = :product_id AND i.variant_id IS :variant_id
                AND json_extract(i.product_snapshot, '$.set') IS NULL
            ORDER BY o.confirmed_at, i.id
        '''), lot).mappings().all()
    return [row for row in rows if row['remaining'] > 0]


@router.post('/{lot_id}/reserve')
def reserve_stock(lot_id: int, payload: ReserveInput, engine: AdminDatabase):
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        lot = lot_detail(conn, lot_id)
        key = str(payload.request_id)
        previous = conn.execute(text('SELECT lot_id, order_item_id, quantity FROM stock_allocations WHERE request_id = :key'),
                                {'key': key}).one_or_none()
        if previous:
            if tuple(previous) != (lot_id, payload.order_item_id, payload.quantity):
                raise HTTPException(status_code=409, detail='Mã yêu cầu đã dùng để giữ một lượng hàng khác.')
            return lot
        if payload.quantity > lot['available']:
            raise HTTPException(status_code=409, detail='Số lượng giữ vượt hàng có thể bán trong lô.')
        line = conn.execute(text('''
            SELECT i.id, i.quantity - MAX(i.cancelled_quantity, COALESCE((
                SELECT SUM(a.quantity) FROM effective_purchase_allocations a WHERE a.order_item_id = i.id
            ), 0))
                - COALESCE((SELECT SUM(a.quantity) FROM stock_allocations a
                            WHERE a.order_item_id = i.id AND a.released_at IS NULL), 0) AS remaining
            FROM order_items i JOIN orders o ON o.id = i.order_id WHERE o.status = 'confirmed' AND i.removed_at IS NULL AND i.id = :item
                AND i.product_id = :product_id AND i.variant_id IS :variant_id AND json_extract(i.product_snapshot, '$.set') IS NULL
        '''), lot | {'item': payload.order_item_id}).mappings().one_or_none()
        if line is None or line['remaining'] < payload.quantity:
            raise HTTPException(status_code=409, detail='Dòng đơn không khớp sản phẩm hoặc đã được phân bổ đủ.')
        conn.execute(text('''
            INSERT INTO stock_allocations (lot_id, order_item_id, quantity, created_at, request_id)
            VALUES (:lot, :item, :quantity, :time, :key)
        '''), {'lot': lot_id, 'item': payload.order_item_id, 'quantity': payload.quantity, 'time': int(time.time()), 'key': key})
        return lot_detail(conn, lot_id)
