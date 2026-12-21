from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text

from backend.auth import AdminDatabase

router = APIRouter(prefix='/api/settings', tags=['settings'])
MAX_VND = 9_007_199_254_740_991


class ShopSettings(BaseModel):
    shop_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    high_value_set_threshold: Annotated[int, Field(strict=True, gt=0, le=MAX_VND)] | None


@router.get('')
def get_settings(engine: AdminDatabase) -> ShopSettings:
    with engine.connect() as conn:
        values = dict(conn.execute(text('''
            SELECT key, value FROM shop_settings
            WHERE key IN ('shop_name', 'high_value_set_threshold')
        ''')).tuples().all())
    threshold = values.get('high_value_set_threshold')
    return ShopSettings(shop_name=values['shop_name'], high_value_set_threshold=int(threshold) if threshold else None)


@router.put('')
def save_settings(payload: ShopSettings, engine: AdminDatabase) -> ShopSettings:
    threshold = payload.high_value_set_threshold
    with engine.begin() as conn:
        conn.execute(text('''
            INSERT INTO shop_settings (key, value) VALUES (:key, :value)
            ON CONFLICT (key) DO UPDATE SET value = excluded.value
        '''), [
            {'key': 'shop_name', 'value': payload.shop_name},
            {'key': 'high_value_set_threshold', 'value': str(threshold) if threshold is not None else ''},
        ])
    return payload
