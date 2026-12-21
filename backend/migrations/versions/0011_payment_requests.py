import sqlalchemy as sa
from alembic import op

revision = '0011_payment_requests'
down_revision = '0010_goods_receipts'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('order_payments', sa.Column('request_id', sa.String(36), nullable=True))
    op.create_index('uq_order_payments_request', 'order_payments', ['request_id'], unique=True)


def downgrade() -> None:
    op.drop_index('uq_order_payments_request', table_name='order_payments')
    op.drop_column('order_payments', 'request_id')
