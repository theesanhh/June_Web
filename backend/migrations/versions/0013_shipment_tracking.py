import sqlalchemy as sa
from alembic import op

revision = '0013_shipment_tracking'
down_revision = '0012_shipments'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('shipments', sa.Column('carrier', sa.String(120), nullable=True))
    op.add_column('shipments', sa.Column('tracking_code', sa.String(120), nullable=True))
    op.add_column('shipments', sa.Column('dispatched_at', sa.Integer, nullable=True))
    op.add_column('shipments', sa.Column('delivered_at', sa.Integer, nullable=True))
    op.add_column('shipments', sa.Column('failure_source', sa.String(12), nullable=True))
    op.add_column('shipments', sa.Column('failure_notes', sa.Text, nullable=True))
    op.add_column('shipments', sa.Column('failed_at', sa.Integer, nullable=True))
    op.add_column('shipments', sa.Column('returned_at', sa.Integer, nullable=True))
    op.create_index('uq_carrier_tracking', 'shipments', [sa.text('lower(carrier)'), sa.text('lower(tracking_code)')], unique=True)


def downgrade() -> None:
    op.drop_index('uq_carrier_tracking', table_name='shipments')
    for column in ('returned_at', 'failed_at', 'failure_notes', 'failure_source', 'delivered_at', 'dispatched_at', 'tracking_code', 'carrier'):
        op.drop_column('shipments', column)
