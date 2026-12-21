import sqlalchemy as sa
from alembic import op

revision = '0022_shipment_exports'
down_revision = '0021_deposit_exemptions'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'shipment_exports',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.Column('selected_ids', sa.Text, nullable=False),
        sa.Column('exported_at', sa.Integer, nullable=False),
    )
    op.create_table(
        'shipment_export_rows',
        sa.Column('export_id', sa.Integer, sa.ForeignKey('shipment_exports.id'), primary_key=True),
        sa.Column('shipment_id', sa.Integer, sa.ForeignKey('shipments.id'), primary_key=True),
    )
    op.create_index('ix_shipment_export_rows_shipment', 'shipment_export_rows', ['shipment_id'])


def downgrade() -> None:
    op.drop_table('shipment_export_rows')
    op.drop_table('shipment_exports')
