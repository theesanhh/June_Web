import sqlalchemy as sa
from alembic import op

revision = '0005_catalog'
down_revision = '0004_customer_links'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'products',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('sku', sa.String(64), nullable=False, unique=True),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('search_name', sa.String(600), nullable=False),
        sa.Column('category', sa.String(100), nullable=False),
        sa.Column('sale_price', sa.BigInteger, nullable=False),
        sa.Column('purchase_estimate', sa.BigInteger, nullable=True),
        sa.Column('shipping_estimate', sa.BigInteger, nullable=True),
        sa.Column('source_url', sa.String(2048), nullable=True),
        sa.Column('notes', sa.Text, nullable=False),
        sa.Column('active', sa.Boolean, nullable=False),
        sa.Column('version', sa.Integer, nullable=False, server_default='1'),
        sa.CheckConstraint('sale_price >= 0 AND purchase_estimate >= 0 AND shipping_estimate >= 0', name='nonnegative_product_prices'),
    )
    op.create_table(
        'product_price_history',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('product_id', sa.Integer, sa.ForeignKey('products.id'), nullable=False),
        sa.Column('sale_price', sa.BigInteger, nullable=False),
        sa.Column('created_at', sa.Integer, nullable=False),
    )
    op.create_index('ix_product_price_history_product', 'product_price_history', ['product_id'])


def downgrade() -> None:
    op.drop_table('product_price_history')
    op.drop_table('products')
