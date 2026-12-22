import sqlalchemy as sa
from alembic import op

revision = '0028_set_component_shipping'
down_revision = '0027_purchase_surplus'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'shipment_item_parts',
        sa.Column('shipment_id', sa.Integer, sa.ForeignKey('shipments.id'), primary_key=True),
        sa.Column('order_item_id', sa.Integer, sa.ForeignKey('order_items.id'), primary_key=True),
        sa.Column('component_position', sa.Integer, primary_key=True),
        sa.Column('quantity', sa.Integer, nullable=False),
        sa.Column('goods_value', sa.BigInteger, nullable=False),
        sa.Column('line_discount', sa.BigInteger, nullable=False),
        sa.CheckConstraint('component_position >= 0 AND quantity > 0 AND goods_value >= 0 AND line_discount >= 0',
                           name='valid_shipment_part'),
    )
    op.create_index('ix_shipment_item_parts_order_item', 'shipment_item_parts', ['order_item_id', 'component_position'])
    op.execute(sa.text('''
        CREATE VIEW shipment_order_items AS
        SELECT shipment_id, order_item_id FROM shipment_items
        UNION SELECT shipment_id, order_item_id FROM shipment_item_parts
    '''))


def downgrade() -> None:
    if op.get_bind().execute(sa.text('SELECT 1 FROM shipment_item_parts LIMIT 1')).scalar():
        raise RuntimeError('The previous schema cannot represent shipments of separate set components.')
    op.execute(sa.text('DROP VIEW shipment_order_items'))
    op.drop_table('shipment_item_parts')
