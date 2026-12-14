"""One morning email to the founder instead of many (Stanley, 14 December 2026).

The daily founder jobs (birthday gestures to approve, partner documents expiring, partner batches overdue, partner
statements drawn up or coming due, Plan vs actual watchlist) run together once a day from 8 AM London time. While
they run, what each would have emailed is collected here, and one email goes out at the end: "LAVE this morning".

Outside that run (a test, or a job called on its own) note() returns False and the caller sends its own email as
before. Website errors and failed background jobs still email straight away (alerts.py): those can't wait.
"""
import threading
from contextlib import contextmanager

from sqlalchemy.orm import Session

SECTIONS = ["Birthdays to approve", "Partners", "Payments due", "Watchlist"]
_local = threading.local()  # only the thread running the morning jobs collects


def note(section: str, title: str, detail: str = "") -> bool:
    """Add a line to this morning's email. False when no morning run is collecting."""
    items = getattr(_local, "items", None)
    if items is None:
        return False
    items.append({"section": section, "title": title, "detail": detail})
    return True


def compose(items: list[dict], admin_url: str) -> tuple[str, str]:
    n = len(items)
    subject = f"LAVE this morning: {n} thing{'s' if n != 1 else ''} for you"
    parts = []
    for s in SECTIONS + sorted({i["section"] for i in items} - set(SECTIONS)):
        rows = [i for i in items if i["section"] == s]
        if not rows:
            continue
        parts.append(s.upper() + "\n" + "\n".join(f"- {r['title']}" + (f"\n  {r['detail']}" if r["detail"] else "") for r in rows))
    text = "\n\n".join(parts) + f"\n\nEverything waiting on you is also on Today in LAVE OS:\n{admin_url}/admin#/today\n"
    return subject, text


@contextmanager
def morning(db: Session):
    """Collect the founder's notes for the duration, then send one email if there's anything in it."""
    _local.items = []
    try:
        yield
    finally:
        items, _local.items = _local.items, None
        if items:
            from app.config import get_settings
            from app.services import mailer, plan
            subject, text = compose(items, get_settings().site_url)
            for to in plan.alert_recipients(db):
                mailer.send(to, subject, text)
