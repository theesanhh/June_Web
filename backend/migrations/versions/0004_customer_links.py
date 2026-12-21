import sqlalchemy as sa
from alembic import op

revision = '0004_customer_links'
down_revision = '0003_customers'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'customer_links',
        sa.Column('linked_id', sa.Integer, sa.ForeignKey('customers.id'), primary_key=True),
        sa.Column('primary_id', sa.Integer, sa.ForeignKey('customers.id'), nullable=False),
        sa.CheckConstraint('linked_id != primary_id', name='cannot_link_self'),
    )
    op.create_index('ix_customer_links_primary', 'customer_links', ['primary_id'])


def downgrade() -> None:
    op.drop_table('customer_links')
