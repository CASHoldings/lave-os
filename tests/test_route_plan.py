"""The evening-before run (app/services/route_plan.py). Test clock: Monday 5 October 2026, 8am."""
import secrets
from datetime import date, datetime

from sqlalchemy import select

from app.models import Booking, BookingKind, BookingMode, BookingStatus, Client, WindowType
from app.services import clock, mailer, route_plan
from tests.test_routes import _on

THU = date(2026, 10, 8)


def _stops(db_session, windows):
    """Home collections on Thursday 8 October, one per (start hour, end hour)."""
    ids = []
    with db_session() as s:
        for frm, to in windows:
            c = Client(email=f"r{secrets.token_hex(4)}@example.com", first_name="Robin")
            s.add(c)
            s.flush()
            b = Booking(client_id=c.id, kind=BookingKind.collection, mode=BookingMode.lave_collects,
                        window_type=WindowType.saver, starts_at=datetime(2026, 10, 8, frm), ends_at=datetime(2026, 10, 8, to))
            s.add(b)
            s.flush()
            ids.append(b.id)
        s.commit()
    return ids


def test_each_stop_gets_an_hour_inside_its_window(api, staff_headers, db_session):
    _on(api, staff_headers, minutes_per_stop=30)
    ids = _stops(db_session, [(16, 19), (16, 19), (16, 19), (20, 22)])
    r = api.get("/api/staff/route-plan", headers=staff_headers, params={"day": THU.isoformat()})
    assert r.status_code == 200, r.text
    stops = r.json()["stops"]
    assert [x["id"] for x in stops] == ids
    hours = [(x["eta_from"][11:16], x["eta_to"][11:16]) for x in stops]
    # 30 minutes a stop from 4pm; the last one can't be seen before its window opens at 8pm.
    assert hours == [("16:00", "17:00"), ("16:30", "17:30"), ("17:00", "18:00"), ("20:00", "21:00")]
    # Admin moves the last stop to the top: everything is planned again.
    r = api.post(f"/api/staff/route-plan/{ids[2]}/move", headers=staff_headers, json={"by": -1})
    assert [x["id"] for x in r.json()["stops"]] == [ids[0], ids[2], ids[1], ids[3]]


def test_the_hour_never_runs_past_the_window(api, staff_headers, db_session):
    _on(api, staff_headers, minutes_per_stop=60)
    _stops(db_session, [(16, 18), (16, 18), (16, 18)])
    stops = api.get("/api/staff/route-plan", headers=staff_headers, params={"day": THU.isoformat()}).json()["stops"]
    assert (stops[2]["eta_from"][11:16], stops[2]["eta_to"][11:16]) == ("17:00", "18:00")


def test_arrival_times_go_out_at_seven_the_evening_before_once(api, staff_headers, db_session):
    _on(api, staff_headers)
    _stops(db_session, [(16, 19), (16, 19)])
    mailer.OUTBOX.clear()
    with db_session() as db:
        assert route_plan.evening(db, datetime(2026, 10, 7, 18, 59)) == 0
        assert route_plan.evening(db, datetime(2026, 10, 7, 19, 0)) == 2
        assert route_plan.evening(db, datetime(2026, 10, 7, 20, 0)) == 0
    sent = [m for m in mailer.OUTBOX if m["subject"] == "Your LAVE arrival time tomorrow"]
    assert len(sent) == 2 and "between 4pm and 5pm" in sent[-1]["text"] + sent[0]["text"]


def test_a_late_booking_does_not_move_hours_already_told(api, staff_headers, db_session):
    _on(api, staff_headers, minutes_per_stop=30)
    first = _stops(db_session, [(16, 19)])
    with db_session() as db:
        route_plan.send_arrival_times(db, THU)
    _stops(db_session, [(16, 19)])
    with db_session() as db:
        b = db.get(Booking, first[0])
        b.route_order = 5  # pushed to the end of the run: its hour still stands
        db.commit()
    stops = api.get("/api/staff/route-plan", headers=staff_headers, params={"day": THU.isoformat()}).json()["stops"]
    told = next(x for x in stops if x["id"] == first[0])
    assert told["eta_from"][11:16] == "16:00" and told["eta_sent"]


def test_driver_two_stops_away(api, staff_headers, db_session):
    _on(api, staff_headers)
    ids = _stops(db_session, [(16, 19)] * 4)
    api.get("/api/staff/route-plan", headers=staff_headers, params={"day": THU.isoformat()})
    clock.freeze(datetime(2026, 10, 8, 16, 10))
    mailer.OUTBOX.clear()
    r = api.patch(f"/api/staff/bookings/{ids[0]}", headers=staff_headers, json={"status": "completed"})
    assert r.status_code == 200, r.text
    with db_session() as db:
        near = [b.id for b in db.scalars(select(Booking).where(Booking.near_sent_at.is_not(None)))]
        third = db.get(Booking, ids[2])
        assert near == [ids[2]]
        email = third.client.email
    assert any(m["to"] == email and m["subject"] == "Your LAVE driver is two stops away" for m in mailer.OUTBOX)
    # The next stop done tells the customer two further on, and nobody is told twice.
    api.patch(f"/api/staff/bookings/{ids[1]}", headers=staff_headers, json={"status": "missed"})
    with db_session() as db:
        assert {b.id for b in db.scalars(select(Booking).where(Booking.near_sent_at.is_not(None)))} == {ids[2], ids[3]}


# Daily suggestions and returns at risk (app/services/route_advice.py)

def test_a_thin_day_near_its_cut_off_is_offered_a_fuller_day(api, staff_headers, db_session):
    from tests.test_routes import _book
    _on(api, staff_headers)
    _book(db_session, date(2026, 10, 8), 3)
    _book(db_session, date(2026, 10, 10), 6)
    advice = api.get("/api/staff/dashboard", headers=staff_headers).json()["route_advice"]
    thu = next(a for a in advice if a["day"] == "2026-10-08")
    assert "3 of 8 collections, cut-off Tue 6 Oct 6pm" in thu["text"] and "Sat 10 Oct (6 booked)" in thu["text"]
    # Saturday's cut-off is more than two days off: no line yet. Tuesday is past its cut-off with nothing booked.
    assert {a["day"] for a in advice} == {"2026-10-08"}


def test_returns_the_partner_cannot_make_are_flagged(api, staff_headers, db_session):
    from app.models import Address, Order
    from app.services import route_advice
    _on(api, staff_headers)
    with db_session() as s:
        c = Client(email=f"r{secrets.token_hex(4)}@example.com", first_name="Robin")
        s.add(c)
        s.flush()
        a = Address(client_id=c.id, line1="22 Northcote Road", postcode="SW11 1YF", city="London")
        o = Order(client_id=c.id)
        s.add_all([a, o])
        s.flush()
        for kind, day in ((BookingKind.collection, 8), (BookingKind.delivery, 10)):
            s.add(Booking(client_id=c.id, order_id=o.id, address_id=a.id, kind=kind, mode=BookingMode.lave_collects,
                          window_type=WindowType.saver, starts_at=datetime(2026, 10, day, 16), ends_at=datetime(2026, 10, day, 19)))
        s.commit()
    # Handed over Thursday 10pm + 48 hours = Saturday 10pm: Saturday's 4pm return can't be made; Tuesday can.
    with db_session() as db:
        risk = route_advice.returns_at_risk(db)
    assert len(risk) == 1 and "Next route day it can make: Tue 13 Oct" in risk[0]["text"]
    # Once partners turn around in 32 hours (Saturday 6am), it's fine.
    _on(api, staff_headers, partner_hours=32)
    with db_session() as db:
        assert route_advice.returns_at_risk(db) == []
