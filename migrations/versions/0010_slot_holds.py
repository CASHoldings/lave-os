"""slot holds: a chosen collection/return slot kept for an hour while the customer shops

Revision ID: 0010_slot_holds
Revises: 0009_garment_allowance
Create Date: 2026-12-14 22:10:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0010_slot_holds'
down_revision = '0009_garment_allowance'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('slot_holds',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('token', sa.String(length=64), nullable=False),
        sa.Column('leg', sa.String(length=12), nullable=False),
        sa.Column('template_id', sa.Integer(), nullable=False),
        sa.Column('starts_at', sa.DateTime(), nullable=False),
        sa.Column('ends_at', sa.DateTime(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['template_id'], ['slot_templates.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('slot_holds', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_slot_holds_expires_at'), ['expires_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_slot_holds_token'), ['token'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('slot_holds', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_slot_holds_token'))
        batch_op.drop_index(batch_op.f('ix_slot_holds_expires_at'))
    op.drop_table('slot_holds')
