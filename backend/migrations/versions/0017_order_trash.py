import sqlalchemy as sa
from alembic import op

revision = '0017_order_trash'
down_revision = '0016_order_cancellations'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'order_id_sequence',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('last_id', sa.Integer, nullable=False),
        sa.CheckConstraint('id = 1', name='single_order_sequence'),
    )
    op.execute(sa.text('INSERT INTO order_id_sequence (id, last_id) SELECT 1, COALESCE(MAX(id), 0) FROM orders'))
    op.add_column('orders', sa.Column('trashed_at', sa.Integer, nullable=True))
    op.drop_index('uq_single_order_draft', table_name='orders')
    op.create_index('uq_single_order_draft', 'orders', ['status'], unique=True,
                    sqlite_where=sa.text("status = 'draft' AND trashed_at IS NULL"))


def downgrade() -> None:
    if op.get_bind().execute(sa.text('SELECT 1 FROM orders WHERE trashed_at IS NOT NULL LIMIT 1')).scalar():
        raise RuntimeError('The previous schema cannot represent drafts in the trash.')
    op.drop_index('uq_single_order_draft', table_name='orders')
    op.drop_column('orders', 'trashed_at')
    op.create_index('uq_single_order_draft', 'orders', ['status'], unique=True, sqlite_where=sa.text("status = 'draft'"))
    op.drop_table('order_id_sequence')
