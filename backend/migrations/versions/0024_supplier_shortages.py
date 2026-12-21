import sqlalchemy as sa
from alembic import op

revision = '0024_supplier_shortages'
down_revision = '0023_order_amendments'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'supplier_shortages',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('batch_id', sa.Integer, nullable=False),
        sa.Column('order_item_id', sa.Integer, nullable=False),
        sa.Column('component_position', sa.Integer, nullable=False),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.Column('reason', sa.Text, nullable=False),
        sa.Column('recorded_at', sa.Integer, nullable=False),
        sa.Column('request_id', sa.String(36), nullable=False, unique=True),
        sa.ForeignKeyConstraint(['batch_id', 'order_item_id', 'component_position'], [
            'purchase_allocations.batch_id', 'purchase_allocations.order_item_id', 'purchase_allocations.component_position',
        ]),
        sa.CheckConstraint('quantity > 0', name='positive_supplier_shortage'),
    )
    op.create_index('ix_supplier_shortages_allocation', 'supplier_shortages', ['batch_id', 'order_item_id', 'component_position'])
    op.execute(sa.text('''
        CREATE VIEW effective_purchase_allocations AS
        SELECT a.batch_id, a.order_item_id, a.component_position, a.quantity AS ordered,
               COALESCE(s.shortage, 0) AS shortage, a.quantity - COALESCE(s.shortage, 0) AS quantity
        FROM purchase_allocations a LEFT JOIN (
            SELECT batch_id, order_item_id, component_position, SUM(quantity) AS shortage
            FROM supplier_shortages GROUP BY batch_id, order_item_id, component_position
        ) s ON s.batch_id = a.batch_id AND s.order_item_id = a.order_item_id AND s.component_position = a.component_position
    '''))


def downgrade() -> None:
    if op.get_bind().execute(sa.text('SELECT 1 FROM supplier_shortages LIMIT 1')).scalar():
        raise RuntimeError('The previous schema cannot represent confirmed supplier shortages.')
    op.execute(sa.text('DROP VIEW effective_purchase_allocations'))
    op.drop_table('supplier_shortages')
