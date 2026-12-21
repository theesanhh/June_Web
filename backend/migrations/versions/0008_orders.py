import sqlalchemy as sa
from alembic import op

revision = '0008_orders'
down_revision = '0007_product_sets'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'orders',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('customer_id', sa.Integer, sa.ForeignKey('customers.id'), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('notes', sa.Text, nullable=False),
        sa.Column('order_discount', sa.BigInteger, nullable=False),
        sa.Column('required_deposit', sa.BigInteger, nullable=True),
        sa.Column('confirmed_at', sa.Integer, nullable=True),
        sa.Column('version', sa.Integer, nullable=False, server_default='1'),
        sa.CheckConstraint("status IN ('draft', 'confirmed', 'completed', 'cancelled')", name='valid_order_status'),
        sa.CheckConstraint('order_discount >= 0 AND required_deposit >= 0', name='nonnegative_order_money'),
    )
    op.create_index('uq_single_order_draft', 'orders', ['status'], unique=True, sqlite_where=sa.text("status = 'draft'"))
    op.create_index('ix_orders_customer', 'orders', ['customer_id'])
    op.create_table(
        'order_items',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('order_id', sa.Integer, sa.ForeignKey('orders.id'), nullable=False),
        sa.Column('product_id', sa.Integer, sa.ForeignKey('products.id'), nullable=False),
        sa.Column('variant_id', sa.Integer, sa.ForeignKey('product_variants.id'), nullable=True),
        sa.Column('product_snapshot', sa.Text, nullable=False),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.Column('unit_price', sa.BigInteger, nullable=False),
        sa.Column('line_discount', sa.BigInteger, nullable=False),
        sa.Column('notes', sa.Text, nullable=False),
        sa.CheckConstraint('quantity > 0 AND unit_price >= 0 AND line_discount >= 0', name='valid_order_item_values'),
    )
    op.create_index('ix_order_items_order', 'order_items', ['order_id'])
    op.create_table(
        'order_payments',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('order_id', sa.Integer, sa.ForeignKey('orders.id'), nullable=False),
        sa.Column('amount', sa.BigInteger, nullable=False),
        sa.Column('recorded_at', sa.Integer, nullable=False),
        sa.CheckConstraint('amount > 0', name='positive_order_payment'),
    )
    op.create_index('ix_order_payments_order', 'order_payments', ['order_id'])


def downgrade() -> None:
    op.drop_table('order_payments')
    op.drop_table('order_items')
    op.drop_table('orders')
