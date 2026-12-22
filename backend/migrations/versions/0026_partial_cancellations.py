import sqlalchemy as sa
from alembic import op

revision = '0026_partial_cancellations'
down_revision = '0025_cancelled_stock'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('order_items', sa.Column('cancelled_quantity', sa.Integer, nullable=False, server_default='0'))
    op.create_table(
        'partial_cancellations',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('order_item_id', sa.Integer, sa.ForeignKey('order_items.id'), nullable=False),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.Column('forfeited_deposit', sa.BigInteger, nullable=False),
        sa.Column('previous_line_discount', sa.BigInteger, nullable=False),
        sa.Column('remaining_line_discount', sa.BigInteger, nullable=False),
        sa.Column('previous_order_discount', sa.BigInteger, nullable=False),
        sa.Column('remaining_order_discount', sa.BigInteger, nullable=False),
        sa.Column('reason', sa.Text, nullable=False),
        sa.Column('cancelled_at', sa.Integer, nullable=False),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.Column('request_payload', sa.Text, nullable=False),
        sa.CheckConstraint('quantity > 0 AND forfeited_deposit >= 0', name='valid_partial_cancellation'),
    )
    op.create_index('ix_partial_cancellations_item', 'partial_cancellations', ['order_item_id'])


def downgrade() -> None:
    if op.get_bind().execute(sa.text('SELECT 1 FROM partial_cancellations LIMIT 1')).scalar():
        raise RuntimeError('The previous schema cannot represent saved partial cancellations.')
    op.drop_table('partial_cancellations')
    op.drop_column('order_items', 'cancelled_quantity')
