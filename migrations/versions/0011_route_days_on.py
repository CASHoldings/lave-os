"""zones and route days: switch them on for the live site (Stanley, 15 Dec 2026)

Zones and route days live in site_settings ("routes.config"), so no tables change. Fresh installs and tests start
with them off (routes.DEFAULTS); this turns them on where LAVE is running. Admin → Settings → Zones & route days can
switch them off again.

Revision ID: 0011_route_days_on
Revises: 0010_slot_holds
Create Date: 2026-12-15 21:00:00
"""
import json

from alembic import op
import sqlalchemy as sa


revision = '0011_route_days_on'
down_revision = '0010_slot_holds'
branch_labels = None
depends_on = None

KEY = "routes.config"


def _set(enabled: bool) -> None:
    conn = op.get_bind()
    row = conn.execute(sa.text("SELECT value FROM site_settings WHERE key = :k"), {"k": KEY}).first()
    saved = json.loads(row[0]) if row and row[0] else {}
    saved["enabled"] = enabled
    if row:
        conn.execute(sa.text("UPDATE site_settings SET value = :v WHERE key = :k"), {"k": KEY, "v": json.dumps(saved)})
    else:
        conn.execute(sa.text("INSERT INTO site_settings (key, value) VALUES (:k, :v)"), {"k": KEY, "v": json.dumps(saved)})


def upgrade() -> None:
    _set(True)


def downgrade() -> None:
    _set(False)
