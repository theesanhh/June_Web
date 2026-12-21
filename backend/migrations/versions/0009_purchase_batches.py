import sqlalchemy as sa
from alembic import op

revision = '0009_purchase_batches'
down_revision = '0008_orders'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'purchase_batches',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.Column('request_payload', sa.Text, nullable=False),
        sa.Column('supplier_ref', sa.String(200), nullable=False),
        sa.Column('notes', sa.Text, nullable=False),
        sa.Column('placed_at', sa.Integer, nullable=False),
    )
    op.create_table(
        'purchase_allocations',
        sa.Column('batch_id', sa.Integer, sa.ForeignKey('purchase_batches.id'), primary_key=True),
        sa.Column('order_item_id', sa.Integer, sa.ForeignKey('order_items.id'), primary_key=True),
        sa.Column('component_position', sa.Integer, primary_key=True),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.CheckConstraint('quantity > 0 AND component_position >= -1', name='valid_purchase_allocation'),
    )
    op.create_index('ix_purchase_allocations_item', 'purchase_allocations', ['order_item_id', 'component_position'])


def downgrade() -> None:
    op.drop_table('purchase_allocations')
    op.drop_table('purchase_batches')
