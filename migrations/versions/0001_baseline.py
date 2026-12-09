"""Baseline: the schema as it stood when LAVE OS moved to Alembic (December 2026).

Nothing to do here. A database made before Alembic is brought up to this point by app.migrate's old top-up and then
marked as being at this revision; a brand-new database is created from the models and marked as being at the latest.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-09
"""

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
