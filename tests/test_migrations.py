"""Database migrations (Alembic): a model change without a migration fails here, before it can reach the live site."""
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from app import migrate
from app.db import Base

BASELINE = Path(__file__).resolve().parent.parent / "migrations" / "baseline_schema_sqlite.sql"


def _engine(tmp_path, name="lave.db"):
    return create_engine(f"sqlite:///{tmp_path / name}")


def _head() -> str:
    return ScriptDirectory.from_config(migrate.alembic_config()).get_current_head()


def _differences(eng) -> list:
    with eng.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True, "render_as_batch": True})
        return compare_metadata(ctx, Base.metadata)


def _version(eng) -> str:
    with eng.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


def test_new_database_is_created_and_marked_at_the_latest_migration(tmp_path):
    eng = _engine(tmp_path)
    notes = migrate.upgrade(eng)
    assert "moved to Alembic migrations" in notes
    assert _version(eng) == _head()
    assert _differences(eng) == []
    assert migrate.upgrade(eng) == []  # nothing more to do the second time


def test_database_from_before_alembic_is_topped_up_then_marked(tmp_path):
    eng = _engine(tmp_path)
    Base.metadata.create_all(eng)
    with eng.begin() as conn:  # as if this column had come after the database was made
        conn.execute(text("ALTER TABLE clients DROP COLUMN staff_notes"))
    assert "staff_notes" not in {c["name"] for c in inspect(eng).get_columns("clients")}
    notes = migrate.upgrade(eng)
    assert "clients.staff_notes" in notes and "moved to Alembic migrations" in notes
    assert _version(eng) == _head()


def test_every_model_change_has_a_migration(tmp_path):
    """The baseline schema plus every revision must equal app/models.py.

    If this fails: `alembic revision --autogenerate -m "what changed"`, read the file it makes, and commit it.
    """
    eng = _engine(tmp_path)
    with eng.begin() as conn:
        for statement in BASELINE.read_text().split(";\n"):
            body = "\n".join(line for line in statement.splitlines() if not line.startswith("--")).strip()
            if body:
                conn.exec_driver_sql(body)
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
        conn.execute(text("INSERT INTO alembic_version VALUES ('0001_baseline')"))
    migrate.upgrade(eng)
    assert _version(eng) == _head()
    assert _differences(eng) == []
