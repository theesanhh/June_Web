import sqlalchemy as sa
from alembic import op

revision = '0012_shipments'
down_revision = '0011_payment_requests'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'shipments',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.Column('request_payload', sa.Text, nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('recipient_name', sa.String(200), nullable=False),
        sa.Column('recipient_phone', sa.String(16), nullable=False),
        sa.Column('address', sa.Text, nullable=False),
        sa.Column('service_pending', sa.Boolean, nullable=False),
        sa.Column('amounts', sa.Text, nullable=False),
        sa.Column('created_at', sa.Integer, nullable=False),
        sa.Column('packed_at', sa.Integer, nullable=True),
        sa.CheckConstraint("status IN ('picking', 'packed', 'dispatched', 'delivered', 'failed', 'returned')", name='valid_shipment_status'),
    )
    op.create_table(
        'shipment_items',
        sa.Column('shipment_id', sa.Integer, sa.ForeignKey('shipments.id'), primary_key=True),
        sa.Column('order_item_id', sa.Integer, sa.ForeignKey('order_items.id'), primary_key=True),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.Column('line_discount', sa.BigInteger, nullable=False),
        sa.CheckConstraint('quantity > 0 AND line_discount >= 0', name='valid_shipment_item'),
    )
    op.create_index('ix_shipment_items_order_item', 'shipment_items', ['order_item_id'])
    op.create_table(
        'shipment_order_discounts',
        sa.Column('shipment_id', sa.Integer, sa.ForeignKey('shipments.id'), primary_key=True),
        sa.Column('order_id', sa.Integer, sa.ForeignKey('orders.id'), primary_key=True),
        sa.Column('amount', sa.BigInteger, nullable=False),
    )
    op.create_index('ix_shipment_discounts_order', 'shipment_order_discounts', ['order_id'])


def downgrade() -> None:
    op.drop_table('shipment_order_discounts')
    op.drop_table('shipment_items')
    op.drop_table('shipments')
