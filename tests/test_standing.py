"""Members' usual collections (app/services/standing.py). Test clock: Monday 5 October 2026, 8am; route days are
Tuesday, Thursday and Saturday, and the address is in zone B (4pm to 10pm)."""
from datetime import datetime, timedelta

from sqlalchemy import select

from app.models import Booking, BookingKind, BookingStatus, Client, Membership, MembershipPlan, MembershipStatus
from app.services import clock, mailer, standing
from tests.test_flow import _address
from tests.test_routes import ZONE_B, _on, _slots


def _member(db_session, plan="elevate"):
    with db_session() as db:
        c = db.scalar(select(Client).where(Client.email == "client@example.com"))
        db.add(Membership(client_id=c.id, plan=MembershipPlan(plan), status=MembershipStatus.active))
        db.commit()


def _thursday_evening(api):
    return next(s for s in _slots(api, window="saver", postcode=ZONE_B) if s["day"] == "2026-10-08" and s["starts_at"][11:13] == "16")


def _usual(db_session):
    with db_session() as db:
        return db.scalars(select(Booking).where(Booking.standing_slot_id.is_not(None), Booking.kind == BookingKind.collection)
                          .order_by(Booking.starts_at)).all()


def test_non_members_have_no_usual_collection(api, client_headers, staff_headers):
    _on(api, staff_headers)
    addr = _address(api, client_headers)
    assert api.get("/api/me/standing", headers=client_headers).json() == {"usual": None, "every_weeks": None}
    s = _thursday_evening(api)
    r = api.put("/api/me/standing", headers=client_headers, json={"template_id": s["template_id"], "day": s["day"], "address_id": addr})
    assert r.status_code == 403


def test_weekly_member_is_booked_two_weeks_ahead_with_returns(api, client_headers, staff_headers, db_session):
    _on(api, staff_headers)
    addr = _address(api, client_headers)
    _member(db_session, "elevate")
    s = _thursday_evening(api)
    r = api.put("/api/me/standing", headers=client_headers, json={"template_id": s["template_id"], "day": s["day"], "address_id": addr})
    assert r.status_code == 200, r.text
    u = r.json()["usual"]
    assert u["every_weeks"] == 1 and u["weekday"] == 3 and u["zone"]["zone"] == "B"
    days = [b.starts_at.date().isoformat() for b in _usual(db_session)]
    assert days == ["2026-10-08", "2026-10-15"]
    with db_session() as db:
        first = db.scalars(select(Booking).where(Booking.standing_slot_id.is_not(None))).first()
        back = next(x for x in first.order.bookings if x.kind == BookingKind.delivery)
        assert back.starts_at == datetime(2026, 10, 10, 16)  # next route day, same window
    # Running again books nothing twice.
    with db_session() as db:
        standing.run(db, clock.local_now())
    assert len(_usual(db_session)) == 2


def test_essence_is_every_other_week(api, client_headers, staff_headers, db_session):
    _on(api, staff_headers)
    addr = _address(api, client_headers)
    _member(db_session, "essence")
    s = _thursday_evening(api)
    api.put("/api/me/standing", headers=client_headers, json={"template_id": s["template_id"], "day": s["day"], "address_id": addr})
    assert [b.starts_at.date().isoformat() for b in _usual(db_session)] == ["2026-10-08"]
    clock.freeze(datetime(2026, 10, 12, 8))
    with db_session() as db:
        standing.run(db, clock.local_now())
    assert [b.starts_at.date().isoformat() for b in _usual(db_session)] == ["2026-10-08", "2026-10-22"]


def test_ask_the_day_before_and_skip_by_six(api, client_headers, staff_headers, db_session):
    _on(api, staff_headers)
    addr = _address(api, client_headers)
    _member(db_session)
    s = _thursday_evening(api)
    api.put("/api/me/standing", headers=client_headers, json={"template_id": s["template_id"], "day": s["day"], "address_id": addr})
    mailer.OUTBOX.clear()
    with db_session() as db:
        assert standing.ask(db, datetime(2026, 10, 7, 9)) == 0  # before 10am
        assert standing.ask(db, datetime(2026, 10, 7, 10)) == 1
        assert standing.ask(db, datetime(2026, 10, 7, 11)) == 0  # once
    mail = next(m for m in mailer.OUTBOX if "bag ready" in m["subject"].lower())
    assert "/usual-collection/" in mail["text"] and "come as planned" in mail["text"]
    first = _usual(db_session)[0]
    # The link: "yes" is recorded on opening; skipping needs the button.
    with db_session() as db:
        token = standing.make_token(db.get(Booking, first.id))
    clock.freeze(datetime(2026, 10, 7, 12))
    page = api.get(f"/usual-collection/{token}/?answer=yes")
    assert page.status_code == 200 and "as planned" in page.text
    assert api.post(f"/usual-collection/{token}/", data={"reply": "skip"}, follow_redirects=False).status_code == 303
    with db_session() as db:
        b = db.get(Booking, first.id)
        assert b.status == BookingStatus.cancelled and b.member_reply == "skip"
        assert all(x.status == BookingStatus.cancelled for x in b.order.bookings)
    # Skipped days aren't booked again, and the next week stays.
    with db_session() as db:
        standing.run(db, clock.local_now())
    assert [b.status for b in _usual(db_session)] == [BookingStatus.cancelled, BookingStatus.scheduled]
    # After 6pm the day before, it's too late to skip.
    second = _usual(db_session)[1]
    clock.freeze(second.starts_at.replace(hour=18, minute=30) - timedelta(days=1))
    r = api.post(f"/api/me/bookings/{second.id}/answer", headers=client_headers, json={"reply": "skip"})
    assert r.status_code == 409 and "as planned" in r.json()["detail"]


def test_stopping_cancels_the_future_ones(api, client_headers, staff_headers, db_session):
    _on(api, staff_headers)
    addr = _address(api, client_headers)
    _member(db_session)
    s = _thursday_evening(api)
    api.put("/api/me/standing", headers=client_headers, json={"template_id": s["template_id"], "day": s["day"], "address_id": addr})
    r = api.delete("/api/me/standing", headers=client_headers)
    assert r.json()["usual"] is None
    assert all(b.status == BookingStatus.cancelled for b in _usual(db_session))
