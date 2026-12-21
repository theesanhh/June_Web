import sqlalchemy as sa
from alembic import op

revision = '0003_customers'
down_revision = '0002_admin'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'customers',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('search_name', sa.String(600), nullable=False),
        sa.Column('instagram', sa.String(30), nullable=True, unique=True),
        sa.Column('buyer_phone', sa.String(16), nullable=True),
        sa.Column('notes', sa.Text, nullable=False),
        sa.Column('version', sa.Integer, nullable=False, server_default='1'),
    )
    op.create_index('ix_customers_buyer_phone', 'customers', ['buyer_phone'])
    op.create_table(
        'customer_addresses',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('customer_id', sa.Integer, sa.ForeignKey('customers.id'), nullable=False),
        sa.Column('recipient_name', sa.String(200), nullable=False),
        sa.Column('recipient_phone', sa.String(16), nullable=True),
        sa.Column('address', sa.Text, nullable=False),
        sa.Column('version', sa.Integer, nullable=False, server_default='1'),
    )
    op.create_index('ix_customer_addresses_customer', 'customer_addresses', ['customer_id'])
    op.create_table(
        'customer_history',
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('customer_id', sa.Integer, sa.ForeignKey('customers.id'), nullable=False),
        sa.Column('event', sa.String(32), nullable=False),
        sa.Column('snapshot', sa.Text, nullable=False),
        sa.Column('created_at', sa.Integer, nullable=False),
    )
    op.create_index('ix_customer_history_customer', 'customer_history', ['customer_id'])


def downgrade() -> None:
    op.drop_table('customer_history')
    op.drop_table('customer_addresses')
    op.drop_table('customers')
