from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text

from backend.auth import AuthDatabase, require_admin
from backend.customers import find_customer

router = APIRouter(prefix='/api/customers', tags=['customers'], dependencies=[Depends(require_admin)])


@router.get('/{customer_id}/purchases')
def purchases(customer_id: int, engine: AuthDatabase, kind: Literal['current', 'archived'] = 'current',
              offset: Annotated[int, Query(ge=0)] = 0):
    keys = {'customer': customer_id, 'offset': offset}
    with engine.connect() as conn:
        find_customer(conn, customer_id)
        if kind == 'archived':
            rows = conn.execute(text('''
                SELECT id, product_name, quantity, unit_price, deposit, ordered_on, source_status, source_sheet, source_row
                FROM archived_orders WHERE customer_id = :customer OR customer_id IN (
                    SELECT linked_id FROM customer_links WHERE primary_id = :customer
                ) ORDER BY ordered_on DESC, id DESC LIMIT 51 OFFSET :offset
            '''), keys).mappings().all()
        else:
            rows = conn.execute(text('''
                SELECT o.id, o.status, o.confirmed_at, o.customer_id,
                    COALESCE(SUM((i.quantity - i.cancelled_quantity) * i.unit_price - i.line_discount), 0) - o.order_discount AS total_amount
                FROM orders o LEFT JOIN order_items i ON i.order_id = o.id AND i.removed_at IS NULL AND i.quantity > i.cancelled_quantity
                WHERE o.status IN ('confirmed', 'completed', 'cancelled') AND (o.customer_id = :customer OR o.customer_id IN (
                    SELECT linked_id FROM customer_links WHERE primary_id = :customer
                )) GROUP BY o.id ORDER BY o.confirmed_at DESC, o.id DESC LIMIT 51 OFFSET :offset
            '''), keys).mappings().all()
    return {'items': rows[:50], 'has_more': len(rows) > 50}
