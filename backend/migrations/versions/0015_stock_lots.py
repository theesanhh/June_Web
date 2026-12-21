import sqlalchemy as sa
from alembic import op

revision = '0015_stock_lots'
down_revision = '0014_cod_settlements'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'stock_lots',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('product_id', sa.Integer, sa.ForeignKey('products.id'), nullable=False),
        sa.Column('variant_id', sa.Integer, sa.ForeignKey('product_variants.id'), nullable=True),
        sa.Column('returned_shipment_id', sa.Integer, sa.ForeignKey('shipments.id'), nullable=True),
        sa.Column('source', sa.String(12), nullable=False),
        sa.Column('condition', sa.String(12), nullable=False),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.Column('resale_price', sa.BigInteger, nullable=True),
        sa.Column('notes', sa.Text, nullable=False),
        sa.Column('received_at', sa.Integer, nullable=False),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.Column('request_payload', sa.Text, nullable=False),
        sa.CheckConstraint('quantity > 0 AND resale_price >= 0', name='valid_lot_quantities'),
    )
    op.create_index('ix_stock_lots_returned_shipment', 'stock_lots', ['returned_shipment_id'])
    op.create_table(
        'stock_allocations',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('lot_id', sa.Integer, sa.ForeignKey('stock_lots.id'), nullable=False),
        sa.Column('order_item_id', sa.Integer, sa.ForeignKey('order_items.id'), nullable=False),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.Column('created_at', sa.Integer, nullable=False),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.CheckConstraint('quantity > 0', name='positive_stock_allocation'),
    )
    op.create_index('ix_stock_allocations_order_item', 'stock_allocations', ['order_item_id'])
    op.create_index('ix_stock_allocations_lot', 'stock_allocations', ['lot_id'])


def downgrade() -> None:
    op.drop_table('stock_allocations')
    op.drop_table('stock_lots')
