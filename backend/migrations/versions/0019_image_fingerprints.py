import sqlalchemy as sa
from alembic import op

revision = '0019_image_fingerprints'
down_revision = '0018_product_images'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('product_images', sa.Column('visual_fingerprint', sa.String(112), nullable=True))
    op.create_index('ix_product_images_digest', 'product_images', ['digest'])


def downgrade() -> None:
    op.drop_index('ix_product_images_digest', table_name='product_images')
    op.drop_column('product_images', 'visual_fingerprint')
