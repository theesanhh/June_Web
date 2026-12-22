import json
from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection


def enforce_cancelled_source(conn: Connection, values: dict, quantity: int) -> None:
    status = conn.execute(text('SELECT status FROM orders WHERE id = :cancelled_order_id'), values).scalar_one_or_none()
    if status is None:
        raise HTTPException(status_code=404, detail='Không tìm thấy đơn hàng cần đối chiếu.')
    received = conn.execute(text('''
        SELECT i.id, i.product_id, i.variant_id, i.product_snapshot, i.cancelled_quantity, i.removed_at,
               i.quantity - i.cancelled_quantity AS active_quantity, l.purchase_position, l.received_position,
               l.good, l.damaged, COALESCE((SELECT SUM(a.quantity) FROM stock_allocations a
                   WHERE a.order_item_id = i.id AND a.released_at IS NULL), 0) AS stock_reserved
        FROM goods_receipt_lines l JOIN order_items i ON i.id = l.order_item_id
        WHERE i.order_id = :cancelled_order_id AND (:status = 'cancelled' OR i.cancelled_quantity > 0)
    '''), values | {'status': status}).mappings().all()
    checked = conn.execute(text('''
        SELECT COALESCE(SUM(quantity), 0) AS total,
               COALESCE(SUM(CASE WHEN condition = 'normal' THEN quantity ELSE 0 END), 0) AS normal
        FROM stock_lots WHERE cancelled_order_id = :cancelled_order_id
            AND product_id = :product_id AND variant_id IS :variant_id
    '''), values).mappings().one()

    product = (values['product_id'], values['variant_id'])
    totals: dict[int, list[int]] = defaultdict(lambda: [0, 0, 0, 0])
    for row in received:
        variant = (row['product_id'], row['variant_id'])
        position = max(row['purchase_position'], row['received_position'])
        if position >= 0:
            part = json.loads(row['product_snapshot'])['set']['components'][position]
            variant = (part['product_id'], part['variant_id'])
        if variant == product:
            entry = totals[row['id']]
            entry[0] += row['good']
            entry[1] += row['good'] + row['damaged']
            entry[2] = row['cancelled_quantity']
            entry[3] = 0 if row['removed_at'] else max(0, row['active_quantity'] - row['stock_reserved'])

    if status == 'cancelled':
        available = sum(total for _, total, _, _ in totals.values()) - checked['total']
    else:
        total_surplus = sum(min(cancelled, max(0, total - needed)) for _, total, cancelled, needed in totals.values())
        available = total_surplus - checked['total']
        if values['condition'] == 'normal':
            good_surplus = sum(min(cancelled, max(0, good - needed)) for good, _, cancelled, needed in totals.values())
            available = min(available, good_surplus - checked['normal'])
    if quantity > available:
        raise HTTPException(status_code=409, detail='Chỉ nhập phần hàng hủy đã kiểm, còn dư sau khi giữ hàng cho phần đơn tiếp tục.')
