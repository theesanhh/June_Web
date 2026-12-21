import sqlalchemy as sa
from alembic import op

revision = '0010_goods_receipts'
down_revision = '0009_purchase_batches'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'goods_receipts',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('batch_id', sa.Integer, sa.ForeignKey('purchase_batches.id'), nullable=False),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.Column('request_payload', sa.Text, nullable=False),
        sa.Column('parcel_code', sa.String(200), nullable=False),
        sa.Column('notes', sa.Text, nullable=False),
        sa.Column('received_at', sa.Integer, nullable=False),
    )
    op.create_index('ix_goods_receipts_batch', 'goods_receipts', ['batch_id'])
    op.create_table(
        'goods_receipt_lines',
        sa.Column('receipt_id', sa.Integer, sa.ForeignKey('goods_receipts.id'), primary_key=True),
        sa.Column('order_item_id', sa.Integer, primary_key=True),
        sa.Column('purchase_position', sa.Integer, primary_key=True),
        sa.Column('received_position', sa.Integer, primary_key=True),
        sa.Column('good', sa.Integer, nullable=False),
        sa.Column('damaged', sa.Integer, nullable=False),
        sa.CheckConstraint('good >= 0 AND damaged >= 0 AND good + damaged > 0', name='valid_receipt_quantity'),
    )


def downgrade() -> None:
    op.drop_table('goods_receipt_lines')
    op.drop_table('goods_receipts')
