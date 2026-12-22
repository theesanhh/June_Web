from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import text

from backend.auth import AuthDatabase, require_admin
from backend.finance import local_midnight, summary

router = APIRouter(prefix='/api/dashboard', tags=['dashboard'], dependencies=[Depends(require_admin)])


@router.get('')
def dashboard(engine: AuthDatabase):
    money = summary(engine)
    period = {'start': local_midnight(money['start']), 'next_day': local_midnight(money['end'] + timedelta(days=1))}
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN')
        products = conn.execute(text('''
            WITH quantities AS (
                SELECT s.shipment_id, s.quantity, i.product_id FROM shipment_items s JOIN order_items i ON i.id = s.order_item_id
                UNION ALL SELECT s.shipment_id, s.quantity,
                    json_extract(i.product_snapshot, '$.set.components[' || s.component_position || '].product_id')
                    FROM shipment_item_parts s JOIN order_items i ON i.id = s.order_item_id
            ) SELECT p.id, p.sku, p.name, SUM(s.quantity) AS units FROM quantities s JOIN shipments h ON h.id = s.shipment_id
            JOIN products p ON p.id = s.product_id
            WHERE h.status = 'delivered' AND h.delivered_at >= :start AND h.delivered_at < :next_day
            GROUP BY p.id ORDER BY units DESC, p.id LIMIT 5
        '''), period).mappings().all()
        customers = conn.execute(text('''
            WITH quantities AS (
                SELECT shipment_id, order_item_id, quantity FROM shipment_items
                UNION ALL SELECT shipment_id, order_item_id, quantity FROM shipment_item_parts
            ) SELECT p.id, p.name, p.instagram, SUM(s.quantity) AS units FROM quantities s
            JOIN shipments h ON h.id = s.shipment_id JOIN order_items i ON i.id = s.order_item_id
            JOIN orders o ON o.id = i.order_id LEFT JOIN customer_links a ON a.linked_id = o.customer_id
            JOIN customers p ON p.id = COALESCE(a.primary_id, o.customer_id)
            WHERE h.status = 'delivered' AND h.delivered_at >= :start AND h.delivered_at < :next_day
            GROUP BY p.id ORDER BY units DESC, p.id LIMIT 5
        '''), period).mappings().all()
        work = conn.execute(text('''
            SELECT (SELECT COUNT(*) FROM orders WHERE status = 'confirmed') AS awaiting_completion,
                   (SELECT COUNT(*) FROM shipments WHERE status = 'picking') AS picking,
                   (SELECT COUNT(*) FROM shipments WHERE status = 'packed') AS packed,
                   (SELECT COUNT(*) FROM shipments WHERE status = 'dispatched') AS dispatched,
                   (SELECT COUNT(*) FROM shipments WHERE status = 'failed') AS failed,
                   (SELECT COUNT(*) FROM customer_bom_records b JOIN shipments h ON h.id = b.shipment_id
                    WHERE b.counted = 1 AND h.failed_at >= :start AND h.failed_at < :next_day) AS confirmed_bom,
                   (SELECT COUNT(*) FROM shipments h WHERE h.status = 'delivered'
                    AND h.delivered_at >= :start AND h.delivered_at < :next_day) AS delivered
        '''), period).mappings().one()
    return {'money': money, 'products': products, 'customers': customers, 'work': dict(work)}
