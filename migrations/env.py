"""Alembic environment: uses the app's own engine (LAVE_DATABASE_URL) and models."""
from alembic import context

import app.models  # noqa: F401  (registers the models)
from app.db import Base, engine

target_metadata = Base.metadata


def run() -> None:
    connectable = context.config.attributes.get("connection")
    if connectable is not None:  # app.migrate passes its connection in
        _configure_and_run(connectable)
        return
    with engine.begin() as conn:  # the alembic command line: LAVE_DATABASE_URL
        _configure_and_run(conn)


def _configure_and_run(conn) -> None:
    # Batch mode lets SQLite (local and tests) alter and drop columns by rebuilding the table.
    context.configure(connection=conn, target_metadata=target_metadata, render_as_batch=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


run()
