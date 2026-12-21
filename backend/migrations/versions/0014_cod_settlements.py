import sqlalchemy as sa
from alembic import op

revision = '0014_cod_settlements'
down_revision = '0013_shipment_tracking'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'cod_settlements',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.Column('request_payload', sa.Text, nullable=False),
        sa.Column('carrier', sa.String(120), nullable=False),
        sa.Column('expected', sa.BigInteger, nullable=False),
        sa.Column('received', sa.BigInteger, nullable=False),
        sa.Column('received_at', sa.Integer, nullable=False),
        sa.Column('notes', sa.Text, nullable=False),
        sa.CheckConstraint('expected > 0 AND received >= 0', name='valid_cod_settlement'),
    )
    op.create_table(
        'cod_settlement_shipments',
        sa.Column('shipment_id', sa.Integer, sa.ForeignKey('shipments.id'), primary_key=True),
        sa.Column('settlement_id', sa.Integer, sa.ForeignKey('cod_settlements.id'), nullable=False),
    )
    op.create_index('ix_cod_settlement_shipments_batch', 'cod_settlement_shipments', ['settlement_id'])
    op.create_index('ix_cod_settlements_received_at', 'cod_settlements', ['received_at'])


def downgrade() -> None:
    op.drop_table('cod_settlement_shipments')
    op.drop_table('cod_settlements')
