import sqlalchemy as sa
from alembic import op

revision = '0016_order_cancellations'
down_revision = '0015_stock_lots'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('stock_allocations', sa.Column('released_at', sa.Integer, nullable=True))
    op.create_table(
        'order_cancellations',
        sa.Column('order_id', sa.Integer, sa.ForeignKey('orders.id'), primary_key=True),
        sa.Column('reason', sa.Text, nullable=False),
        sa.Column('disposition', sa.String(16), nullable=False),
        sa.Column('amount', sa.BigInteger, nullable=False),
        sa.Column('cancelled_at', sa.Integer, nullable=False),
        sa.Column('refund_at', sa.Integer, nullable=True),
        sa.Column('had_purchases', sa.Boolean, nullable=False),
        sa.CheckConstraint("disposition IN ('refund', 'held_outside', 'forfeit') AND amount >= 0", name='valid_cancellation_values'),
    )
    op.create_index('ix_order_cancellations_refund_at', 'order_cancellations', ['refund_at'])


def downgrade() -> None:
    op.drop_table('order_cancellations')
    op.drop_column('stock_allocations', 'released_at')
