import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.auth import router as admin_router
from backend.automatic_backup import run_daily_backup
from backend.backup_routes import router as backup_router
from backend.bom import router as bom_router
from backend.cancellations import router as cancellations_router
from backend.catalog import router as catalog_router
from backend.china_parcels import router as china_parcels_router
from backend.customer_import import router as customer_import_router
from backend.customer_purchase_history import router as purchase_history_router
from backend.customers import router as customers_router
from backend.dashboard import router as dashboard_router
from backend.database import ROOT, database_path, open_database
from backend.deposit_routes import router as deposit_router
from backend.excel_import_preview import router as import_preview_router
from backend.excel_reports import router as reports_router
from backend.finance import router as finance_router
from backend.historical_import import router as historical_import_router
from backend.image_search import router as image_search_router
from backend.inventory import router as inventory_router
from backend.order_amendments import router as amendments_router
from backend.orders import router as orders_router
from backend.partial_cancellations import router as partial_cancellation_router
from backend.product_images import router as product_images_router
from backend.procurement import router as procurement_router
from backend.product_sets import router as product_sets_router
from backend.receiving import router as receiving_router
from backend.recipient_ocr import router as recipient_ocr_router
from backend.recipient_text import router as recipient_text_router
from backend.settings import router as settings_router
from backend.set_shipping import router as set_shipping_router
from backend.shipment_exports import router as shipment_exports_router
from backend.shipping import router as shipping_router
from backend.supplier_shortages import router as supplier_shortages_router
from backend.surplus_purchases import router as surplus_purchases_router
from backend.transport import router as transport_router
from backend.tracking_import import router as tracking_import_router
from backend.variants import router as variants_router

logger = logging.getLogger('uvicorn.error')


class Health(BaseModel):
    status: Literal['ok'] = 'ok'
    database: Literal['ready'] = 'ready'
    shop_name: str


def create_app(db_path: Path | None = None, dist_dir: Path | None = None) -> FastAPI:
    path = db_path if db_path is not None else database_path()
    dist = dist_dir if dist_dir is not None else ROOT / 'frontend' / 'dist'
    automatic_backup = db_path is None and os.environ.get('JUNE_AUTO_BACKUP', '1') != '0'

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.db_path = path
        app.state.engine = open_database(path)
        backup_task = asyncio.create_task(run_daily_backup(path)) if automatic_backup else None
        try:
            yield
        finally:
            if backup_task is not None:
                backup_task.cancel()
                with suppress(asyncio.CancelledError):
                    await backup_task
            app.state.engine.dispose()

    app = FastAPI(title='June OMS', version='0.1.0', lifespan=lifespan)

    @app.get('/api/health')
    def health() -> Health:
        try:
            if path.is_file():
                with app.state.engine.connect() as connection:
                    shop_name = connection.execute(
                        text('SELECT value FROM shop_settings WHERE key = :key'),
                        {'key': 'shop_name'},
                    ).scalar_one_or_none()
                if shop_name is not None:
                    return Health(shop_name=shop_name)
        except SQLAlchemyError as error:
            logger.warning('SQLite readiness check failed (%s).', type(error).__name__)
        raise HTTPException(status_code=503, detail='Database chưa sẵn sàng.')

    app.include_router(admin_router)
    app.include_router(deposit_router)
    app.include_router(settings_router)
    app.include_router(backup_router)
    app.include_router(customers_router)
    app.include_router(purchase_history_router)
    app.include_router(catalog_router)
    app.include_router(variants_router)
    app.include_router(product_sets_router)
    app.include_router(orders_router)
    app.include_router(procurement_router)
    app.include_router(china_parcels_router)
    app.include_router(supplier_shortages_router)
    app.include_router(surplus_purchases_router)
    app.include_router(receiving_router)
    app.include_router(shipping_router)
    app.include_router(set_shipping_router)
    app.include_router(transport_router)
    app.include_router(bom_router)
    app.include_router(finance_router)
    app.include_router(dashboard_router)
    app.include_router(inventory_router)
    app.include_router(cancellations_router)
    app.include_router(partial_cancellation_router)
    app.include_router(amendments_router)
    app.include_router(product_images_router)
    app.include_router(image_search_router)
    app.include_router(recipient_text_router)
    app.include_router(recipient_ocr_router)
    app.include_router(reports_router)
    app.include_router(shipment_exports_router)
    app.include_router(import_preview_router)
    app.include_router(historical_import_router)
    app.include_router(customer_import_router)
    app.include_router(tracking_import_router)
    if (dist / 'index.html').is_file():
        app.mount('/', StaticFiles(directory=dist, html=True), name='frontend')

    return app


app = create_app()
