import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.auth import router as admin_router
from backend.backup_routes import router as backup_router
from backend.cancellations import router as cancellations_router
from backend.catalog import router as catalog_router
from backend.customers import router as customers_router
from backend.database import ROOT, database_path, open_database
from backend.finance import router as finance_router
from backend.inventory import router as inventory_router
from backend.orders import router as orders_router
from backend.product_images import router as product_images_router
from backend.procurement import router as procurement_router
from backend.product_sets import router as product_sets_router
from backend.receiving import router as receiving_router
from backend.settings import router as settings_router
from backend.shipping import router as shipping_router
from backend.transport import router as transport_router
from backend.variants import router as variants_router

logger = logging.getLogger('uvicorn.error')


class Health(BaseModel):
    status: Literal['ok'] = 'ok'
    database: Literal['ready'] = 'ready'
    shop_name: str


def create_app(db_path: Path | None = None, dist_dir: Path | None = None) -> FastAPI:
    path = db_path if db_path is not None else database_path()
    dist = dist_dir if dist_dir is not None else ROOT / 'frontend' / 'dist'

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.db_path = path
        app.state.engine = open_database(path)
        try:
            yield
        finally:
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
    app.include_router(settings_router)
    app.include_router(backup_router)
    app.include_router(customers_router)
    app.include_router(catalog_router)
    app.include_router(variants_router)
    app.include_router(product_sets_router)
    app.include_router(orders_router)
    app.include_router(procurement_router)
    app.include_router(receiving_router)
    app.include_router(shipping_router)
    app.include_router(transport_router)
    app.include_router(finance_router)
    app.include_router(inventory_router)
    app.include_router(cancellations_router)
    app.include_router(product_images_router)
    if (dist / 'index.html').is_file():
        app.mount('/', StaticFiles(directory=dist, html=True), name='frontend')

    return app


app = create_app()
