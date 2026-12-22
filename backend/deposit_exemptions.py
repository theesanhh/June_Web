from calendar import monthrange
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.engine import Connection

VIETNAM = timezone(timedelta(hours=7))


def after_three_months(day: date) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + 3, 12)
    month += 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def primary_customer(conn: Connection, customer_id: int) -> int:
    primary = conn.execute(text('SELECT primary_id FROM customer_links WHERE linked_id = :id'),
                           {'id': customer_id}).scalar_one_or_none()
    return primary if primary is not None else customer_id


def last_completed_on(conn: Connection, customer_id: int) -> date | None:
    timestamp = conn.execute(text('''
        SELECT MAX(h.delivered_at) FROM shipments h JOIN shipment_order_items s ON s.shipment_id = h.id
        JOIN order_items i ON i.id = s.order_item_id JOIN orders o ON o.id = i.order_id
        WHERE h.status = 'delivered' AND o.status = 'completed' AND (o.customer_id = :id OR o.customer_id IN (
            SELECT linked_id FROM customer_links WHERE primary_id = :id
        ))
    '''), {'id': customer_id}).scalar_one()
    return datetime.fromtimestamp(timestamp, VIETNAM).date() if timestamp is not None else None


def exemption_status(conn: Connection, customer_id: int) -> dict:
    primary = primary_customer(conn, customer_id)
    row = conn.execute(text('''
        SELECT enabled, high_value_sets, expires_on FROM deposit_exemptions WHERE customer_id = :id
    '''), {'id': primary}).mappings().one_or_none()
    expires_on = row['expires_on'] if row else None
    today = datetime.now(VIETNAM).date().isoformat()
    enabled = bool(row and row['enabled'])
    return {'enabled': enabled, 'active': enabled and bool(expires_on and expires_on >= today),
            'high_value_sets': bool(row and row['high_value_sets']), 'expires_on': expires_on,
            'primary_customer_id': primary}


def renew_current_exemptions(conn: Connection, shipment_id: int, delivered_at: int) -> None:
    today = datetime.fromtimestamp(delivered_at, VIETNAM).date()
    conn.execute(text('''
        UPDATE deposit_exemptions SET expires_on = :expires_on
        WHERE enabled = 1 AND expires_on >= :today AND customer_id IN (
            SELECT COALESCE(l.primary_id, o.customer_id) FROM orders o JOIN order_items i ON i.order_id = o.id
            JOIN shipment_order_items s ON s.order_item_id = i.id LEFT JOIN customer_links l ON l.linked_id = o.customer_id
            WHERE s.shipment_id = :id AND o.status = 'completed'
        )
    '''), {'expires_on': after_three_months(today).isoformat(), 'today': today.isoformat(), 'id': shipment_id})
