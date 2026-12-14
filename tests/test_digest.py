"""One morning email to the founder (digest.py), and Today's "Needs you" list (needs_you.py)."""
from datetime import date

from app.models import PartnerStatus, PlanWatch
from app.services import digest, mailer, partners, plan
from tests.test_partners import _partner


def test_morning_jobs_send_one_email(db_session, monkeypatch):
    alerts = []
    monkeypatch.setattr("app.services.alerts.report", lambda kind, detail: alerts.append(kind) or True)
    with db_session() as s:
        _partner(s, insurance_expires=date(2026, 10, 20))
        plan.seed_watches(s)
        for w in s.query(PlanWatch).all():
            w.active = w.metric == "average_order"
        s.commit()
        monkeypatch.setattr(plan, "watch_value", lambda db, w, today: 4200)
        mailer.OUTBOX.clear()
        with digest.morning(s):
            assert partners.remind_expiring(s, date(2026, 10, 5)) == 1
            assert plan.check_watches(s, date(2026, 10, 5))
            assert not mailer.OUTBOX  # nothing goes until the run ends
        assert not alerts  # no separate partner alert
        subjects = {m["subject"] for m in mailer.OUTBOX}
        assert subjects == {"LAVE this morning: 2 things for you"}
        assert {m["to"] for m in mailer.OUTBOX} == set(plan.alert_recipients(s))
        text = mailer.OUTBOX[0]["text"]
        assert "PARTNERS" in text and "Insurance" in text and "WATCHLIST" in text and "/admin#/today" in text


def test_nothing_to_say_sends_nothing(db_session):
    with db_session() as s:
        mailer.OUTBOX.clear()
        with digest.morning(s):
            pass
        assert not mailer.OUTBOX
    assert digest.note("Partners", "x") is False  # outside the morning run, callers email as before


def test_needs_you_on_today(api, db_session, staff_headers):
    with db_session() as s:
        _partner(s, status=PartnerStatus.onboarding)
    d = api.get("/api/staff/dashboard", headers=staff_headers).json()
    assert any("onboarding step" in n["text"] and n["href"].startswith("#/partners/") for n in d["needs_you"])
