"""Brings the database up to date: `python -m app.migrate` (also run by app.release on every deploy).

Migrations are Alembic revisions in migrations/versions/. After changing app/models.py, add one with
`alembic revision --autogenerate -m "what changed"`, read it, and commit it; tests/test_migrations.py fails until you do.

A database made before Alembic (no alembic_version table) is brought up to date once by the old top-up below, which
only adds tables and columns, and then marked as being at the latest revision. So is a brand-new database.
"""
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect, text

from app.db import Base, engine
import app.models  # noqa: F401  (registers the models)


def _enum_values(eng: Engine) -> list[str]:
    """Postgres keeps an enum's values in the database: add any new ones (e.g. a new order status)."""
    if eng.dialect.name != "postgresql":
        return []
    added = []
    with eng.connect() as conn:
        conn = conn.execution_options(isolation_level="AUTOCOMMIT")  # ALTER TYPE … ADD VALUE can't run in a transaction
        seen = set()
        for table in Base.metadata.sorted_tables:
            for col in table.columns:
                name, values = getattr(col.type, "name", None), getattr(col.type, "enums", None)
                if not name or not values or name in seen:
                    continue
                seen.add(name)
                have = set(conn.execute(text("SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                                             "WHERE t.typname = :n"), {"n": name}).scalars())
                for v in values:
                    if have and v not in have:
                        conn.execute(text(f"ALTER TYPE {name} ADD VALUE IF NOT EXISTS '{v}'"))
                        added.append(f"{name}.{v}")
    return added


def alembic_config() -> Config:
    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    return cfg


def _alembic(eng: Engine, fn, *args) -> None:
    """Run an Alembic command on this engine (migrations/env.py picks up the connection)."""
    cfg = alembic_config()
    with eng.begin() as conn:
        cfg.attributes["connection"] = conn
        fn(cfg, *args)


def _version(eng: Engine) -> str | None:
    with eng.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


def upgrade(eng: Engine | None = None) -> list[str]:
    """Brings the database up to date. Returns a short note per change made."""
    eng = eng or engine
    if "alembic_version" in inspect(eng).get_table_names():
        before = _version(eng)
        _alembic(eng, command.upgrade, "head")
        after = _version(eng)
        changes = [f"migration {before} → {after}"] if before != after else []
    else:
        changes = _legacy_top_up(eng)
        _alembic(eng, command.stamp, "head")
        changes.append("moved to Alembic migrations")
    # Alembic doesn't add new values to Postgres enums (e.g. a new order status), so that's still done here.
    return changes + _enum_values(eng)


def _legacy_top_up(eng: Engine) -> list[str]:
    """The pre-Alembic way: create missing tables and add missing columns. Used once per database."""
    Base.metadata.create_all(eng)
    added = []
    insp = inspect(eng)
    with eng.begin() as conn:
        for table in Base.metadata.sorted_tables:
            existing = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in existing:
                    continue
                ddl_type = col.type.compile(dialect=eng.dialect)
                default = ""
                if col.default is not None and getattr(col.default, "is_scalar", False):
                    v = col.default.arg
                    if isinstance(v, bool):  # Postgres wants TRUE/FALSE; SQLite accepts both
                        default = f" DEFAULT {'TRUE' if v else 'FALSE'}"
                    else:
                        default = f" DEFAULT {repr(v)}"
                elif isinstance(col.type.python_type, type) and col.type.python_type in (list, dict):
                    default = " DEFAULT '[]'" if col.type.python_type is list else " DEFAULT '{}'"
                conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {ddl_type}{default}'))
                added.append(f"{table.name}.{col.name}")
    return added


if __name__ == "__main__":
    print("Changes:", upgrade() or "nothing")
    from app.db import SessionLocal
    from app.services.wardrobe import backfill
    with SessionLocal() as db:
        print("Wardrobe pieces created for existing garments:", backfill(db))
