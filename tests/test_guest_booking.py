"""Book first, account last (app/routers/guest.py)."""
from sqlalchemy import select

from app.models import Client
from app.services import bot_guard, mailer
from tests.test_flow import _slots

ADDRESS = {"line1": "1 Haydon Way", "postcode": "sw11 1yf"}


def _start(api, **kw):
    body = {"first_name": "Ada", "last_name": "Lovelace", "email": "ada@example.com", "phone": "07700 900123",
            "address": ADDRESS, "t": bot_guard.form_token(), **kw}
    return api.post("/api/guest/start", json=body)


def test_guest_sees_times_and_terms_without_signing_in(api):
    assert api.get("/api/me").status_code == 401
    terms = api.get("/api/guest/terms").json()
    assert terms["level"] is None and terms["credit_pence"] == 0 and "saver" in terms["amounts"]
    slot = next(s for s in _slots(api, window="saver") if s["available"])
    r = api.get("/api/guest/earliest-return", params={"collection_end": slot["ends_at"]})
    assert r.status_code == 200 and r.json()["earliest_return"]
    page = api.get("/book/", follow_redirects=False)
    assert page.status_code == 200 and "lave-booking" in page.text and "No account needed" in page.text


def test_details_at_the_end_open_the_account_and_book(api, db_session):
    r = _start(api)
    assert r.status_code == 200, r.text
    assert r.json()["email"] == "ada@example.com"
    me = api.get("/api/me").json()  # signed in on this device, no password, no email to confirm first
    assert me["phone"] and me["addresses"][0]["postcode"] == "SW11 1YF" and me["addresses"][0]["is_default"]
    slot = next(s for s in _slots(api, window="saver") if s["available"])
    b = api.post("/api/me/bookings", json={"collection": {"template_id": slot["template_id"], "day": slot["day"]},
                                           "address_id": me["addresses"][0]["id"]})
    assert b.status_code == 201, b.text
    with db_session() as s:
        c = s.scalar(select(Client).where(Client.email == "ada@example.com"))
        assert c.password_hash is None


def test_existing_email_gets_a_link_not_a_session(api, db_session):
    with db_session() as s:
        s.add(Client(email="ada@example.com", first_name="Ada"))
        s.commit()
    mailer.OUTBOX.clear()
    r = _start(api)
    assert r.status_code == 409 and "sign-in link" in r.json()["detail"]
    assert api.get("/api/me").status_code == 401
    assert any(m["to"] == "ada@example.com" and "sign-in" in m["subject"].lower() for m in mailer.OUTBOX)


def test_checks(api):
    assert _start(api, phone="12").status_code in (400, 422)
    assert _start(api, address={"line1": "1 Road", "postcode": "M1 1AA"}).status_code == 400  # not in the area
    assert _start(api, website="http://spam").status_code == 400


def test_guest_booking_works_with_cloudflare_check_switched_on(api, monkeypatch):
    """The booking form never shows the Cloudflare check, so it mustn't be asked for one (live bug, 14 Dec 2026)."""
    from app.config import get_settings
    s = get_settings()
    monkeypatch.setattr(s, "turnstile_site_key", "0x4AAA")
    monkeypatch.setattr(s, "turnstile_secret", "0x4BBB")
    r = _start(api)
    assert r.status_code == 200, r.text
