from sqlalchemy import text
from sqlalchemy.engine import Connection


def grouped_revenue(conn: Connection, period: dict) -> dict[str, int]:
    rows = conn.execute(text('''
        WITH contents AS (
            SELECT s.shipment_id, s.order_item_id, -1 AS position, i.order_id, i.sale_class,
                   s.quantity * i.unit_price - s.line_discount AS net_goods
            FROM shipment_items s JOIN order_items i ON i.id = s.order_item_id
            JOIN shipments h ON h.id = s.shipment_id
            WHERE h.status = 'delivered' AND h.delivered_at >= :start AND h.delivered_at < :end
            UNION ALL
            SELECT p.shipment_id, p.order_item_id, p.component_position, i.order_id, i.sale_class, p.goods_value - p.line_discount
            FROM shipment_item_parts p JOIN order_items i ON i.id = p.order_item_id
            JOIN shipments h ON h.id = p.shipment_id
            WHERE h.status = 'delivered' AND h.delivered_at >= :start AND h.delivered_at < :end
        ) SELECT c.sale_class, c.net_goods, COALESCE(d.amount, 0) AS discount,
                 SUM(c.net_goods) OVER (PARTITION BY c.shipment_id, c.order_id) AS group_goods,
                 SUM(c.net_goods) OVER (PARTITION BY c.shipment_id, c.order_id ORDER BY c.order_item_id, c.position
                     ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cumulative_goods
        FROM contents c LEFT JOIN shipment_order_discounts d ON d.shipment_id = c.shipment_id AND d.order_id = c.order_id
    '''), period).mappings()
    totals = {'normal': 0, 'sale': 0, 'unclassified': 0}
    for row in rows:
        amount = row['net_goods']
        denominator = row['group_goods']
        cumulative = row['cumulative_goods']
        discount = row['discount']
        if denominator:
            assigned = cumulative * discount // denominator - (cumulative - amount) * discount // denominator
            amount -= assigned
        totals[row['sale_class'] or 'unclassified'] += amount
    return totals
