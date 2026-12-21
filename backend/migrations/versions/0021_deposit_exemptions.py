import sqlalchemy as sa
from alembic import op

revision = '0021_deposit_exemptions'
down_revision = '0020_customer_bom'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'deposit_exemptions',
        sa.Column('customer_id', sa.Integer, sa.ForeignKey('customers.id'), primary_key=True),
        sa.Column('enabled', sa.Boolean, nullable=False),
        sa.Column('high_value_sets', sa.Boolean, nullable=False),
        sa.Column('expires_on', sa.String(10), nullable=True),
    )


def downgrade() -> None:
    op.drop_table('deposit_exemptions')
