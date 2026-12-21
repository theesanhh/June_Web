import sqlalchemy as sa
from alembic import op

revision = '0025_cancelled_stock'
down_revision = '0024_supplier_shortages'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text('ALTER TABLE stock_lots ADD COLUMN cancelled_order_id INTEGER REFERENCES orders(id)'))
    op.create_index('ix_stock_lots_cancelled_order', 'stock_lots', ['cancelled_order_id'])


def downgrade() -> None:
    if op.get_bind().execute(sa.text('SELECT 1 FROM stock_lots WHERE cancelled_order_id IS NOT NULL LIMIT 1')).scalar():
        raise RuntimeError('The previous schema cannot represent stock that references a cancelled order.')
    op.drop_index('ix_stock_lots_cancelled_order', table_name='stock_lots')
    op.drop_column('stock_lots', 'cancelled_order_id')
