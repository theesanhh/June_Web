import sqlalchemy as sa
from alembic import op

revision = '0020_customer_bom'
down_revision = '0019_image_fingerprints'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'customer_bom_records',
        sa.Column('shipment_id', sa.Integer, sa.ForeignKey('shipments.id'), primary_key=True),
        sa.Column('customer_id', sa.Integer, sa.ForeignKey('customers.id'), nullable=False),
        sa.Column('counted', sa.Boolean, nullable=False),
        sa.Column('notes', sa.Text, nullable=False),
        sa.Column('decided_at', sa.Integer, nullable=False),
    )
    op.create_index('ix_customer_bom_customer', 'customer_bom_records', ['customer_id'])


def downgrade() -> None:
    op.drop_table('customer_bom_records')
