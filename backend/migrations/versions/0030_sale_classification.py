import sqlalchemy as sa
from alembic import op

revision = '0030_sale_classification'
down_revision = '0029_china_parcels'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("ALTER TABLE order_items ADD COLUMN sale_class TEXT CHECK(sale_class IN ('normal', 'sale'))"))


def downgrade() -> None:
    if op.get_bind().execute(sa.text('SELECT 1 FROM order_items WHERE sale_class IS NOT NULL LIMIT 1')).scalar():
        raise RuntimeError('The previous schema cannot preserve order line sale classifications.')
    op.drop_column('order_items', 'sale_class')
