import sqlalchemy as sa
from alembic import op

revision = '0023_order_amendments'
down_revision = '0022_shipment_exports'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('order_items', sa.Column('removed_at', sa.Integer, nullable=True))
    op.create_table(
        'order_amendments',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('order_id', sa.Integer, sa.ForeignKey('orders.id'), nullable=False),
        sa.Column('previous', sa.Text, nullable=False),
        sa.Column('result', sa.Text, nullable=False),
        sa.Column('reason', sa.Text, nullable=False),
        sa.Column('created_at', sa.Integer, nullable=False),
    )
    op.create_index('ix_order_amendments_order', 'order_amendments', ['order_id'])


def downgrade() -> None:
    if op.get_bind().execute(sa.text('SELECT 1 FROM order_items WHERE removed_at IS NOT NULL LIMIT 1')).scalar():
        raise RuntimeError('The previous schema cannot represent replaced or removed order lines.')
    op.drop_table('order_amendments')
    op.drop_column('order_items', 'removed_at')
