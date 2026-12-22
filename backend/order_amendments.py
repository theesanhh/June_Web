import json
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints, model_validator
from sqlalchemy import text
from sqlalchemy.engine import Connection

from backend.auth import AuthDatabase, require_admin
from backend.catalog import Amount
from backend.orders import OrderLine, Reference, load_order, order_totals, snapshot_item, suggested_deposit

router = APIRouter(prefix='/api/orders/{order_id}/amendments', tags=['orders'], dependencies=[Depends(require_admin)])


class Amendment(BaseModel):
    version: Reference
    line_id: Reference | None = None
    replacement: OrderLine | None = None
    order_discount: Amount
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]

    @model_validator(mode='after')
    def require_change(self):
        if self.line_id is None and self.replacement is None:
            raise ValueError('Chọn dòng cần sửa hoặc nhập một sản phẩm bổ sung.')
        return self


def locked_quantities(conn: Connection, order: dict) -> dict[int, int]:
    bought = conn.execute(text('''
        SELECT a.order_item_id, a.component_position, SUM(a.quantity) AS quantity FROM effective_purchase_allocations a
        JOIN order_items i ON i.id = a.order_item_id WHERE i.order_id = :id GROUP BY a.order_item_id, a.component_position
    '''), {'id': order['id']}).mappings().all()
    stock = dict(conn.execute(text('''
        SELECT a.order_item_id, SUM(a.quantity) FROM stock_allocations a JOIN order_items i ON i.id = a.order_item_id
        WHERE i.order_id = :id AND a.released_at IS NULL GROUP BY a.order_item_id
    '''), {'id': order['id']}).tuples().all())
    lines = {item['id']: item for item in order['items']}
    locked = {item_id: 0 for item_id in lines}
    for row in bought:
        item_id = row['order_item_id']
        if item_id not in lines:
            continue
        position = row['component_position']
        unit = lines[item_id]['product_snapshot']['set']['components'][position]['quantity'] if position >= 0 else 1
        locked[item_id] = max(locked[item_id], (row['quantity'] + unit - 1) // unit)
    return {item_id: max(0, quantity - lines[item_id]['cancelled_quantity']) + stock.get(item_id, 0)
            for item_id, quantity in locked.items()}


def has_shipment(conn: Connection, order_id: int) -> bool:
    return conn.execute(text('''
        SELECT 1 FROM shipment_order_items s JOIN order_items i ON i.id = s.order_item_id WHERE i.order_id = :id LIMIT 1
    '''), {'id': order_id}).scalar() == 1


@router.get('')
def amendment_status(order_id: int, engine: AuthDatabase):
    with engine.connect() as conn:
        order = load_order(conn, order_id)
        can_edit = order['status'] == 'confirmed' and not has_shipment(conn, order_id)
        locked = locked_quantities(conn, order) if can_edit else {}
        past = conn.execute(text('''
            SELECT id, reason, created_at, previous, result FROM order_amendments WHERE order_id = :id ORDER BY id DESC
        '''), {'id': order_id}).mappings().all()
    return {'can_edit': can_edit, 'locked': locked, 'history': [dict(event) | {
        'previous': json.loads(event['previous']), 'result': json.loads(event['result']),
    } for event in past]}


@router.post('')
def amend_order(order_id: int, payload: Amendment, engine: AuthDatabase):
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        order = load_order(conn, order_id)
        if order['status'] != 'confirmed' or order['version'] != payload.version or has_shipment(conn, order_id):
            raise HTTPException(status_code=409, detail='Đơn đã thay đổi hoặc đã có lần giao. Hãy kiểm tra lại trước khi sửa.')
        locked = locked_quantities(conn, order)
        old = next((item for item in order['items'] if item['id'] == payload.line_id), None)
        if payload.line_id is not None and old is None:
            raise HTTPException(status_code=404, detail='Không tìm thấy dòng sản phẩm trong đơn.')
        keep = locked[old['id']] if old else 0
        if old and keep >= old['quantity']:
            raise HTTPException(status_code=409, detail='Dòng này đã đặt hoặc giữ đủ hàng. Phần đó cần giữ nguyên.')
        replacement = None
        if payload.replacement:
            replacement = payload.replacement.model_dump()
            replacement['product_snapshot'] = snapshot_item(conn, replacement)
        items = [line for line in order['items'] if old is None or line['id'] != old['id']]
        kept_item = None
        if keep:
            kept_item = old | {'quantity': keep, 'line_discount': old['line_discount'] * keep // old['quantity']}
            items.append(kept_item)
        if replacement:
            items.append(replacement)
        if not items:
            raise HTTPException(status_code=422, detail='Đơn phải còn ít nhất một dòng sản phẩm. Có thể hủy toàn bộ đơn nếu cần.')
        if len(items) > 100:
            raise HTTPException(status_code=422, detail='Mỗi đơn hỗ trợ tối đa 100 dòng sản phẩm.')
        order_totals(items, payload.order_discount)
        required = suggested_deposit(conn, order['customer_id'], items)
        if kept_item:
            conn.execute(text('''
                UPDATE order_items SET quantity = :quantity + cancelled_quantity, line_discount = :line_discount WHERE id = :id
            '''), kept_item)
        elif old:
            conn.execute(text('UPDATE order_items SET removed_at = :now WHERE id = :id'), {'id': old['id'], 'now': int(time.time())})
        if replacement:
            conn.execute(text('''
                INSERT INTO order_items (order_id, product_id, variant_id, product_snapshot, quantity, unit_price, line_discount, notes, sale_class)
                VALUES (:order, :product_id, :variant_id, :snapshot, :quantity, :unit_price, :line_discount, :notes, :sale_class)
            '''), replacement | {'order': order_id, 'snapshot': json.dumps(replacement['product_snapshot'], ensure_ascii=False)})
        conn.execute(text('''
            UPDATE orders SET order_discount = :discount, required_deposit = :required, version = version + 1 WHERE id = :id
        '''), {'id': order_id, 'discount': payload.order_discount, 'required': required})
        result = load_order(conn, order_id)
        conn.execute(text('''
            INSERT INTO order_amendments (order_id, previous, result, reason, created_at)
            VALUES (:order, :previous, :result, :reason, :time)
        '''), {'order': order_id, 'previous': json.dumps({'items': order['items'], 'discount': order['order_discount']}, ensure_ascii=False),
               'result': json.dumps({'items': result['items'], 'discount': result['order_discount']}, ensure_ascii=False),
               'reason': payload.reason, 'time': int(time.time())})
        return result
