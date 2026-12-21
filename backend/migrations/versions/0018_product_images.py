import sqlalchemy as sa
from alembic import op

revision = '0018_product_images'
down_revision = '0017_order_trash'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'product_images',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('product_id', sa.Integer, sa.ForeignKey('products.id'), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('width', sa.Integer, nullable=False),
        sa.Column('height', sa.Integer, nullable=False),
        sa.Column('created_at', sa.Integer, nullable=False),
        sa.UniqueConstraint('product_id', 'digest', name='distinct_product_image'),
    )


def downgrade() -> None:
    op.drop_table('product_images')
