"""Rate limits live in the database, so a restart or a second server doesn't reset them."""
from datetime import timedelta

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models import RateLimitHit
from app.services import accounts


def _sessions():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def test_limit_counts_attempts_and_blocks_after_the_limit():
    accounts.use_sessions(_sessions())
    try:
        assert accounts.allow("contact:1.2.3.4", 2, 3600)
        assert not accounts.blocked("contact:1.2.3.4", 2, 3600)
        assert accounts.allow("contact:1.2.3.4", 2, 3600)
        assert accounts.blocked("contact:1.2.3.4", 2, 3600)
        assert not accounts.allow("contact:1.2.3.4", 2, 3600)
        assert accounts.allow("contact:5.6.7.8", 2, 3600)  # another address has its own count
    finally:
        accounts.use_sessions(None)


def test_limit_is_shared_by_every_server_on_the_same_database():
    factory = _sessions()
    accounts.use_sessions(factory)
    try:
        assert accounts.allow("login:1.2.3.4", 1, 900)
        accounts.use_sessions(factory)  # as if a restarted or second server
        assert not accounts.allow("login:1.2.3.4", 1, 900)
    finally:
        accounts.use_sessions(None)


def test_old_attempts_stop_counting_and_are_cleared(monkeypatch):
    factory = _sessions()
    accounts.use_sessions(factory)
    real = accounts._utcnow
    try:
        start = real()
        monkeypatch.setattr(accounts, "_utcnow", lambda: start)
        assert accounts.allow("register:1.2.3.4", 1, 3600)
        monkeypatch.setattr(accounts, "_utcnow", lambda: start + timedelta(hours=2))
        assert accounts.allow("register:1.2.3.4", 1, 3600)  # the first attempt is outside the window
        monkeypatch.setattr(accounts, "_utcnow", lambda: start + timedelta(days=2))
        assert accounts.allow("other", 5, 60)
        with factory() as db:  # attempts over a day old are deleted
            assert db.scalar(select(func.count()).select_from(RateLimitHit)) == 1
    finally:
        accounts.use_sessions(None)
