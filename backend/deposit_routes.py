from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text

from backend.auth import AuthDatabase, require_admin
from backend.customers import find_customer, record_change
from backend.deposit_exemptions import VIETNAM, after_three_months, exemption_status, last_completed_on, primary_customer

router = APIRouter(prefix='/api/customers', tags=['customers'], dependencies=[Depends(require_admin)])


class ExemptionInput(BaseModel):
    enabled: bool
    high_value_sets: bool = False


@router.put('/{customer_id}/deposit-exemption')
def configure_exemption(customer_id: int, payload: ExemptionInput, engine: AuthDatabase):
    with engine.begin() as conn:
        conn.exec_driver_sql('BEGIN IMMEDIATE')
        find_customer(conn, customer_id)
        primary = primary_customer(conn, customer_id)
        expires = None
        if payload.enabled:
            last = last_completed_on(conn, primary)
            if not last or after_three_months(last) < datetime.now(VIETNAM).date():
                raise HTTPException(status_code=409, detail='Chỉ cấp miễn cọc nếu khách có đơn hoàn thành trong ba tháng gần đây.')
            expires = after_three_months(last).isoformat()
        values = {'customer': primary, 'enabled': payload.enabled, 'sets': payload.enabled and payload.high_value_sets, 'expires': expires}
        conn.execute(text('''
            INSERT INTO deposit_exemptions (customer_id, enabled, high_value_sets, expires_on)
            VALUES (:customer, :enabled, :sets, :expires)
            ON CONFLICT(customer_id) DO UPDATE SET enabled = excluded.enabled, high_value_sets = excluded.high_value_sets,
                expires_on = excluded.expires_on
        '''), values)
        status = exemption_status(conn, customer_id)
        record_change(conn, primary, 'deposit_exemption', status)
        return status
