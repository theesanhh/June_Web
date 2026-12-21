import sqlalchemy as sa
from alembic import op

revision = '0007_product_sets'
down_revision = '0006_variants'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'product_sets',
        sa.Column('product_id', sa.Integer, sa.ForeignKey('products.id'), primary_key=True),
        sa.Column('supplier_mode', sa.String(12), nullable=False),
        sa.Column('freeship_units', sa.Integer, nullable=False),
        sa.Column('version', sa.Integer, nullable=False, server_default='1'),
        sa.CheckConstraint("supplier_mode IN ('whole', 'components')", name='valid_supplier_mode'),
        sa.CheckConstraint('freeship_units > 0', name='positive_freeship_units'),
    )
    op.create_table(
        'product_set_components',
        sa.Column('set_product_id', sa.Integer, sa.ForeignKey('product_sets.product_id'), primary_key=True),
        sa.Column('position', sa.Integer, primary_key=True),
        sa.Column('product_id', sa.Integer, sa.ForeignKey('products.id'), nullable=False),
        sa.Column('variant_id', sa.Integer, sa.ForeignKey('product_variants.id'), nullable=True),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.CheckConstraint('set_product_id != product_id AND quantity > 0', name='valid_set_component'),
    )
    op.create_index('ix_set_components_product', 'product_set_components', ['product_id'])


def downgrade() -> None:
    op.drop_table('product_set_components')
    op.drop_table('product_sets')
