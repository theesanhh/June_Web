import json

from sqlalchemy import text
from sqlalchemy.engine import Connection


def order_fully_delivered(conn: Connection, order_id: int) -> bool:
    items = conn.execute(text('''
        SELECT id, product_snapshot, quantity - cancelled_quantity AS quantity FROM order_items
        WHERE order_id = :id AND removed_at IS NULL AND quantity > cancelled_quantity
    '''), {'id': order_id}).mappings().all()
    whole = dict(conn.execute(text('''
        SELECT i.id, SUM(s.quantity) FROM order_items i JOIN shipment_items s ON s.order_item_id = i.id
        JOIN shipments h ON h.id = s.shipment_id WHERE i.order_id = :id AND h.status = 'delivered' GROUP BY i.id
    '''), {'id': order_id}).tuples().all())
    partial = conn.execute(text('''
        SELECT p.order_item_id, p.component_position, SUM(p.quantity) AS quantity FROM shipment_item_parts p
        JOIN order_items i ON i.id = p.order_item_id JOIN shipments h ON h.id = p.shipment_id
        WHERE i.order_id = :id AND h.status = 'delivered' GROUP BY p.order_item_id, p.component_position
    '''), {'id': order_id}).mappings().all()
    by_part = {(row['order_item_id'], row['component_position']): row['quantity'] for row in partial}
    for item in items:
        needed = item['quantity'] - whole.get(item['id'], 0)
        if needed <= 0:
            continue
        config = json.loads(item['product_snapshot'])['set']
        if not config or any(by_part.get((item['id'], pos), 0) < needed * part['quantity']
                             for pos, part in enumerate(config['components'])):
            return False
    return bool(items)


def set_progress(conn: Connection, item: dict) -> list[dict]:
    config = item['product_snapshot']['set']
    if not config:
        return []
    rows = conn.execute(text('''
        SELECT purchase_position, received_position, SUM(good) AS good FROM goods_receipt_lines
        WHERE order_item_id = :id GROUP BY purchase_position, received_position
    '''), item).mappings().all()
    received = {(row['purchase_position'], row['received_position']): row['good'] for row in rows}
    parts = conn.execute(text('''
        SELECT component_position, SUM(quantity) FROM shipment_item_parts WHERE order_item_id = :id GROUP BY component_position
    '''), item).tuples().all()
    shipped = dict(parts)
    result = []
    for position, part in enumerate(config['components']):
        key = (position, -1) if config['supplier_mode'] == 'components' else (-1, position)
        reserved = item['reserved'] * part['quantity'] + shipped.get(position, 0)
        remaining = item['quantity'] * part['quantity'] - reserved
        ready = max(0, min(remaining, received.get(key, 0) - reserved))
        result.append(part | {'position': position, 'unallocated': remaining, 'ready': ready})
    return result
