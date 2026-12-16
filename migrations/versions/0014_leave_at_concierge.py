"""partner buildings: a resident's visit can be collected from, and returned to, the concierge desk

Revision ID: 0014_leave_at_concierge
Revises: 0013_route_plan
Create Date: 2026-12-15 23:45:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0014_leave_at_concierge'
down_revision = '0013_route_plan'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('bookings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('leave_at_concierge', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table('bookings', schema=None) as batch_op:
        batch_op.drop_column('leave_at_concierge')
