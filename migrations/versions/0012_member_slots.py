"""member standing slots: a member's usual collection, and their yes/skip answer on each booking

Revision ID: 0012_member_slots
Revises: 0011_route_days_on
Create Date: 2026-12-15 20:44:34.366040
"""
from alembic import op
import sqlalchemy as sa


revision = '0012_member_slots'
down_revision = '0011_route_days_on'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('member_slots',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('client_id', sa.Integer(), nullable=False),
    sa.Column('template_id', sa.Integer(), nullable=False),
    sa.Column('address_id', sa.Integer(), nullable=False),
    sa.Column('first_day', sa.Date(), nullable=False),
    sa.Column('every_weeks', sa.Integer(), nullable=False),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.Column('updated_at', sa.DateTime(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.ForeignKeyConstraint(['address_id'], ['addresses.id'], ),
    sa.ForeignKeyConstraint(['client_id'], ['clients.id'], ),
    sa.ForeignKeyConstraint(['template_id'], ['slot_templates.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('client_id')
    )
    with op.batch_alter_table('bookings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('standing_slot_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('standing_asked_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('member_reply', sa.String(length=8), nullable=False, server_default=''))
        batch_op.create_foreign_key('fk_bookings_standing_slot', 'member_slots', ['standing_slot_id'], ['id'], ondelete='SET NULL')



def downgrade() -> None:
    with op.batch_alter_table('bookings', schema=None) as batch_op:
        batch_op.drop_constraint('fk_bookings_standing_slot', type_='foreignkey')
        batch_op.drop_column('member_reply')
        batch_op.drop_column('standing_asked_at')
        batch_op.drop_column('standing_slot_id')

    op.drop_table('member_slots')
