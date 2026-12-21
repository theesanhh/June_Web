import sqlalchemy as sa
from alembic import op

revision = '0006_variants'
down_revision = '0005_catalog'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'product_variants',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('product_id', sa.Integer, sa.ForeignKey('products.id'), nullable=False),
        sa.Column('color', sa.String(100), nullable=False),
        sa.Column('size', sa.String(100), nullable=False),
        sa.Column('style', sa.String(100), nullable=False),
        sa.Column('attribute_key', sa.String(1000), nullable=False),
        sa.Column('sale_price', sa.BigInteger, nullable=True),
        sa.Column('active', sa.Boolean, nullable=False),
        sa.Column('version', sa.Integer, nullable=False, server_default='1'),
        sa.UniqueConstraint('product_id', 'attribute_key', name='distinct_product_attributes'),
        sa.CheckConstraint('sale_price >= 0', name='nonnegative_variant_price'),
    )


def downgrade() -> None:
    op.drop_table('product_variants')
