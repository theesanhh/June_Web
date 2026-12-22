import sqlalchemy as sa
from alembic import op

revision = '0029_china_parcels'
down_revision = '0028_set_component_shipping'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'china_parcels',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('code', sa.String(200, collation='NOCASE'), nullable=False, unique=True),
        sa.Column('first_received_at', sa.Integer, nullable=False),
        sa.Column('weight_grams', sa.Integer, nullable=True),
        sa.Column('notes', sa.Text, nullable=False, server_default=''),
        sa.Column('version', sa.Integer, nullable=False, server_default='1'),
        sa.CheckConstraint('weight_grams > 0', name='positive_china_parcel_weight'),
    )
    op.create_index('ix_goods_receipts_parcel_code', 'goods_receipts', [sa.text('parcel_code COLLATE NOCASE')])
    op.execute(sa.text('''
        INSERT INTO china_parcels (code, first_received_at)
        SELECT parcel_code, MIN(received_at) FROM goods_receipts
        WHERE parcel_code != '' GROUP BY parcel_code COLLATE NOCASE
    '''))


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM china_parcels WHERE weight_grams IS NOT NULL OR notes != '' LIMIT 1")).scalar():
        raise RuntimeError('The previous schema cannot represent parcel weight and notes.')
    op.drop_index('ix_goods_receipts_parcel_code', table_name='goods_receipts')
    op.drop_table('china_parcels')
