import sqlalchemy as sa
from alembic import op

revision = '0031_historical_import'
down_revision = '0030_sale_classification'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'historical_import_batches',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('source_sha256', sa.String(64), nullable=False),
        sa.Column('source_sheet', sa.String(99), nullable=False),
        sa.Column('imported_at', sa.Integer, nullable=False),
    )
    op.create_table(
        'archived_orders',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('batch_id', sa.Integer, sa.ForeignKey('historical_import_batches.id'), nullable=False),
        sa.Column('source_sha256', sa.String(64), nullable=False),
        sa.Column('source_sheet', sa.String(99), nullable=False),
        sa.Column('source_row', sa.Integer, nullable=False),
        sa.Column('fingerprint', sa.String(64), nullable=False),
        sa.Column('customer_id', sa.Integer, sa.ForeignKey('customers.id'), nullable=True),
        sa.Column('product_id', sa.Integer, sa.ForeignKey('products.id'), nullable=True),
        sa.Column('customer_name', sa.String(200), nullable=False),
        sa.Column('instagram', sa.String(200), nullable=False),
        sa.Column('product_name', sa.String(200), nullable=False),
        sa.Column('sku', sa.String(64), nullable=False),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.Column('unit_price', sa.BigInteger, nullable=False),
        sa.Column('deposit', sa.BigInteger, nullable=True),
        sa.Column('ordered_on', sa.String(10), nullable=True),
        sa.Column('source_status', sa.String(200), nullable=False),
        sa.Column('sale_class', sa.String(8), nullable=True),
        sa.Column('address', sa.Text, nullable=False),
        sa.Column('recipient_phone', sa.String(64), nullable=False),
        sa.Column('notes', sa.Text, nullable=False),
        sa.UniqueConstraint('source_sha256', 'source_sheet', 'source_row', name='unique_archived_source_row'),
        sa.CheckConstraint('quantity > 0 AND unit_price >= 0 AND deposit >= 0', name='valid_archived_order'),
    )
    op.create_index('ix_archived_orders_fingerprint', 'archived_orders', ['fingerprint'])
    op.create_index('ix_archived_orders_customer', 'archived_orders', ['customer_id'])


def downgrade() -> None:
    if op.get_bind().execute(sa.text('SELECT 1 FROM archived_orders LIMIT 1')).scalar():
        raise RuntimeError('The previous schema cannot represent imported historical orders.')
    op.drop_table('archived_orders')
    op.drop_table('historical_import_batches')
