import sqlalchemy as sa
from alembic import op

revision = '0027_purchase_surplus'
down_revision = '0026_partial_cancellations'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'purchase_surplus',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('batch_id', sa.Integer, sa.ForeignKey('purchase_batches.id'), nullable=False),
        sa.Column('product_id', sa.Integer, sa.ForeignKey('products.id'), nullable=False),
        sa.Column('variant_id', sa.Integer, sa.ForeignKey('product_variants.id'), nullable=True),
        sa.Column('product_snapshot', sa.Text, nullable=False),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.CheckConstraint('quantity > 0', name='positive_surplus_quantity'),
    )
    op.create_index('ix_purchase_surplus_batch', 'purchase_surplus', ['batch_id'])
    op.execute(sa.text('ALTER TABLE stock_lots ADD COLUMN surplus_purchase_id INTEGER REFERENCES purchase_surplus(id)'))
    op.create_index('ix_stock_lots_surplus_purchase', 'stock_lots', ['surplus_purchase_id'])


def downgrade() -> None:
    if op.get_bind().execute(sa.text('SELECT 1 FROM purchase_surplus LIMIT 1')).scalar():
        raise RuntimeError('The previous schema cannot represent purchases made for unallocated stock.')
    op.drop_index('ix_stock_lots_surplus_purchase', table_name='stock_lots')
    op.drop_column('stock_lots', 'surplus_purchase_id')
    op.drop_table('purchase_surplus')
