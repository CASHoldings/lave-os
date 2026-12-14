"""Client sign-in on the LAVE website: passwords, emailed links, and simple rate limits."""
import hashlib
import re
import secrets
from urllib.parse import quote
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.auth import hash_password, verify_password
from app.config import get_settings
from app.db import SessionLocal
from app.models import Client, LoginToken, RateLimitHit
from app.services import letters
from app.services.clock import local_now

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LINK_MINUTES = {"signin": 30, "verify": 24 * 60, "reset": 30}
MIN_PASSWORD = 10

# A dummy hash so a missing account takes as long to check as a wrong password.
_DUMMY_HASH = hash_password("timing-equaliser-not-a-password")


class AccountError(Exception):
    pass


def normalise_email(email: str) -> str:
    return email.strip().lower()


def valid_email(email: str) -> bool:
    return bool(EMAIL_RE.match(email)) and len(email) <= 255


# Rate limiting, kept in the database so it survives a restart and holds across servers.
# Each check uses its own short transaction, so a hit counts even if the request then fails.
_sessions = SessionLocal
_KEEP = timedelta(days=1)  # longer than any window in use


def use_sessions(factory) -> None:
    """Point the rate limits at another database (tests)."""
    global _sessions
    _sessions = factory or SessionLocal


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _count(db: Session, key: str, since: datetime) -> int:
    return db.scalar(select(func.count()).select_from(RateLimitHit)
                     .where(RateLimitHit.key == key, RateLimitHit.at > since)) or 0


def allow(key: str, limit: int, window_seconds: int) -> bool:
    """Count one attempt for `key`; False (and not counted) if `limit` attempts were already made in the window."""
    now = _utcnow()
    key = key[:320]
    with _sessions() as db:
        db.execute(delete(RateLimitHit).where(RateLimitHit.at < now - max(_KEEP, timedelta(seconds=window_seconds))))
        if _count(db, key, now - timedelta(seconds=window_seconds)) >= limit:
            db.commit()
            return False
        db.add(RateLimitHit(key=key, at=now))
        db.commit()
    return True


def blocked(key: str, limit: int, window_seconds: int) -> bool:
    """Whether `key` has already used up its `limit` (without counting this check)."""
    with _sessions() as db:
        return _count(db, key[:320], _utcnow() - timedelta(seconds=window_seconds)) >= limit


def reset_limits() -> None:
    with _sessions() as db:
        db.execute(delete(RateLimitHit))
        db.commit()


def safe_next(target: str | None, default: str = "/account/") -> str:
    """Only allow redirects to paths on this site."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return default


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_link(db: Session, client: Client, purpose: str, next_path: str = "/account/") -> str:
    token = secrets.token_urlsafe(32)
    db.add(LoginToken(client_id=client.id, token_hash=_hash(token), purpose=purpose,
                      expires_at=local_now() + timedelta(minutes=LINK_MINUTES[purpose])))
    db.commit()
    return f"{get_settings().site_url}/account/link/{token}/?next={quote(safe_next(next_path))}"


def consume_link(db: Session, token: str) -> tuple[Client, str] | None:
    row = db.scalar(select(LoginToken).where(LoginToken.token_hash == _hash(token)))
    if not row or row.used_at or row.expires_at < local_now():
        return None
    row.used_at = local_now()
    client = db.get(Client, row.client_id)
    if client and not client.email_verified_at:
        client.email_verified_at = local_now()
    db.commit()
    return (client, row.purpose) if client else None


def register(db: Session, first_name: str, last_name: str, email: str, password: str, next_path: str) -> None:
    """Create an account and email a verification link. Never reveals whether the email already exists."""
    email = normalise_email(email)
    if not first_name.strip() or not valid_email(email):
        raise AccountError("Enter your first name and a valid email address.")
    # No password by default (Stanley, 14 Dec 2026): sign-in is by emailed link. One can still be set later.
    if password and len(password) < MIN_PASSWORD:
        raise AccountError(f"Choose a password of at least {MIN_PASSWORD} characters.")
    client = db.scalar(select(Client).where(Client.email == email))
    if client is None:
        client = Client(email=email, first_name=first_name.strip()[:120], last_name=last_name.strip()[:120],
                        password_hash=hash_password(password) if password else None)
        db.add(client)
        db.commit()
        link = issue_link(db, client, "verify", next_path)
        letters.send(email, "Welcome to LAVE", client.first_name, [
            "How lovely to have you with us.",
            "Please confirm your email address to finish setting up your LAVE account.",
            letters.Button("Confirm my email", link),
            "This link works once and expires in 24 hours. If you didn't create an account with LAVE, there's nothing "
            "you need to do and nothing will happen.",
        ], letters.SOON)
    else:
        # Someone already has this email (perhaps from a booking or the old site). Don't set a password from an
        # unverified request: send a sign-in link to the real owner instead.
        link = issue_link(db, client, "signin", next_path)
        password_note = ("If you've forgotten your password, you can set a new one once you're signed in."
                         if client.password_hash else
                         "Once you're signed in, you can set a password so signing in next time is quicker.")
        letters.send(email, "Welcome back to LAVE", client.first_name, [
            "How lovely to see you again.",
            "Someone tried to open a new LAVE account with this email address. We hope it was you. You already have "
            "an account with us, so there's no need to start over.",
            letters.Button("Sign in to your account", link),
            f"This link works once and expires in 30 minutes. {password_note}",
            "If this wasn't you, there's nothing you need to do. Your account is safe and nothing has changed.",
        ])


def authenticate(db: Session, email: str, password: str) -> Client:
    email = normalise_email(email)
    client = db.scalar(select(Client).where(Client.email == email))
    if not client or not client.password_hash:
        verify_password(password, _DUMMY_HASH)
        raise AccountError("Email or password is incorrect.")
    if not verify_password(password, client.password_hash):
        raise AccountError("Email or password is incorrect.")
    if not client.email_verified_at:
        link = issue_link(db, client, "verify")
        letters.send(email, "Confirm your LAVE account", client.first_name, [
            "You're almost there.",
            "Before you can sign in, please confirm your email address.",
            letters.Button("Confirm my email", link),
            "This link works once and expires in 24 hours. If you didn't try to sign in to LAVE, there's nothing you "
            "need to do.",
        ], letters.SOON)
        raise AccountError("Confirm your email first. We've sent you a new link.")
    return client


def awaiting_confirmation(client: Client) -> bool:
    """Signed up on the website with a password but hasn't clicked the confirmation link yet."""
    return bool(client.password_hash and not client.email_verified_at)


def resend_confirmation(db: Session, client: Client) -> bool:
    """A fresh confirmation link, sent by LAVE from the admin (e.g. when the first one went to junk). Returns True
    if the mail server accepted it."""
    link = issue_link(db, client, "verify")
    return letters.send(client.email, "Confirm your LAVE account", client.first_name, [
        "Here is a new link to confirm your email address and finish setting up your LAVE account.",
        letters.Button("Confirm my email", link),
        "This link works once and expires in 24 hours. If our earlier email went to your junk folder, marking this "
        "one as not junk helps our emails reach your inbox in future.",
    ], letters.SOON)


def send_signin_link(db: Session, email: str, next_path: str, purpose: str = "signin") -> None:
    """Email a sign-in (or reset) link if the account exists. Silent either way."""
    email = normalise_email(email)
    client = db.scalar(select(Client).where(Client.email == email))
    if not client:
        return
    link = issue_link(db, client, purpose, next_path)
    if purpose == "reset":
        letters.send(email, "Reset your LAVE password", client.first_name, [
            "We received a request to reset the password for your LAVE account.",
            letters.Button("Choose a new password", link),
            "This link works once and expires in 30 minutes. If you didn't ask to reset your password, there's nothing "
            "you need to do. Your password stays the same and your account is safe.",
        ])
    else:
        letters.send(email, "Your LAVE sign-in link", client.first_name, [
            "Here is the link you asked for to sign in to your LAVE account.",
            letters.Button("Sign in to your account", link),
            "This link works once and expires in 30 minutes. If you didn't ask for it, there's nothing you need to do. "
            "Your account is safe and nothing has changed.",
        ])


def set_password(db: Session, client: Client, password: str) -> None:
    # No password by default (Stanley, 14 Dec 2026): sign-in is by emailed link. One can still be set later.
    if password and len(password) < MIN_PASSWORD:
        raise AccountError(f"Choose a password of at least {MIN_PASSWORD} characters.")
    client.password_hash = hash_password(password)
    db.commit()
