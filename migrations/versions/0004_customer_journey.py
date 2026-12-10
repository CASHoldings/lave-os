"""customer journey

Revision ID: 0004_customer_journey
Revises: 0003_stock_holds
Create Date: 2026-12-10 22:20:05.742168
"""
from alembic import op
import sqlalchemy as sa


revision = '0004_customer_journey'
down_revision = '0003_stock_holds'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('client_nudges',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('client_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=30), nullable=False),
    sa.Column('period', sa.String(length=30), nullable=False),
    sa.Column('sent_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['client_id'], ['clients.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('client_id', 'kind', 'period')
    )
    with op.batch_alter_table('client_nudges', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_client_nudges_client_id'), ['client_id'], unique=False)

    op.create_table('order_feedback',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('order_id', sa.Integer(), nullable=False),
    sa.Column('client_id', sa.Integer(), nullable=False),
    sa.Column('key', sa.String(length=32), nullable=False),
    sa.Column('asked_at', sa.DateTime(), nullable=False),
    sa.Column('score', sa.Integer(), nullable=True),
    sa.Column('note', sa.Text(), nullable=False),
    sa.Column('answered_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['client_id'], ['clients.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['order_id'], ['orders.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('order_id')
    )
    with op.batch_alter_table('order_feedback', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_order_feedback_client_id'), ['client_id'], unique=False)

    with op.batch_alter_table('clients', schema=None) as batch_op:
        batch_op.add_column(sa.Column('referral_code', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('referred_by_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('referral_rewarded_at', sa.DateTime(), nullable=True))
        # Existing clients: check-in emails on.
        batch_op.add_column(sa.Column('nudges_off', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.create_unique_constraint('uq_clients_referral_code', ['referral_code'])
        batch_op.create_foreign_key('fk_clients_referred_by_id', 'clients', ['referred_by_id'], ['id'], ondelete='SET NULL')

    with op.batch_alter_table('memberships', schema=None) as batch_op:
        batch_op.add_column(sa.Column('founding_number', sa.Integer(), nullable=True))
        batch_op.create_unique_constraint('uq_memberships_founding_number', ['founding_number'])


def downgrade() -> None:
    with op.batch_alter_table('memberships', schema=None) as batch_op:
        batch_op.drop_constraint('uq_memberships_founding_number', type_='unique')
        batch_op.drop_column('founding_number')

    with op.batch_alter_table('clients', schema=None) as batch_op:
        batch_op.drop_constraint('fk_clients_referred_by_id', type_='foreignkey')
        batch_op.drop_constraint('uq_clients_referral_code', type_='unique')
        batch_op.drop_column('nudges_off')
        batch_op.drop_column('referral_rewarded_at')
        batch_op.drop_column('referred_by_id')
        batch_op.drop_column('referral_code')

    with op.batch_alter_table('order_feedback', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_order_feedback_client_id'))
    op.drop_table('order_feedback')
    with op.batch_alter_table('client_nudges', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_client_nudges_client_id'))
    op.drop_table('client_nudges')
