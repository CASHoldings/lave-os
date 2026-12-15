"""route plan: each stop's place in the run and its one-hour arrival window, told the evening before

Revision ID: 0013_route_plan
Revises: 0012_member_slots
Create Date: 2026-12-15 21:00:34.804052
"""
from alembic import op
import sqlalchemy as sa


revision = '0013_route_plan'
down_revision = '0012_member_slots'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('bookings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('route_order', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('eta_from', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('eta_to', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('eta_sent_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('near_sent_at', sa.DateTime(), nullable=True))



def downgrade() -> None:
    with op.batch_alter_table('bookings', schema=None) as batch_op:
        batch_op.drop_column('near_sent_at')
        batch_op.drop_column('eta_sent_at')
        batch_op.drop_column('eta_to')
        batch_op.drop_column('eta_from')
        batch_op.drop_column('route_order')

