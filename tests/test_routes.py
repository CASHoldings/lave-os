"""Zones and route days (app/services/routes.py). The test clock is Monday 5 October 2026, 8am, so the route days that
week are Tuesday 6, Thursday 8 and Saturday 10 October."""
from datetime import date, datetime

from app.services import routes
from tests.test_flow import _address

ZONE_A = "SW11 4YW"   # Nine Elms & Battersea Park, 7am to noon
ZONE_B = "SW11 1YF"   # Between the Commons, 4pm to 10pm (the address _address() adds)


def _on(api, staff_headers, **body):
    r = api.put("/api/staff/routes", headers=staff_headers, json={"enabled": True, **body})
    assert r.status_code == 200, r.text
    return r.json()


def _slots(api, **params):
    r = api.get("/api/slots", params={"start": "2026-10-05", "days": 7, **params})
    assert r.status_code == 200, r.text
    return r.json()


def test_every_launch_sector_has_a_zone(api, staff_headers):
    r = api.get("/api/staff/routes", headers=staff_headers).json()
    cov = r["coverage"]
    assert cov["unassigned"] == [] and cov["outside_area"] == []
    assert sum(cov["postcodes_by_zone"].values()) == 1743
    assert set(cov["postcodes_by_zone"]) == {"A", "B", "C"}
    assert r["days"] == [1, 3, 5] and r["enabled"] is False  # off until switched on (live: migration 0011)


def test_customers_see_only_their_zones_route_days_and_hours(api, staff_headers):
    _on(api, staff_headers)
    a = _slots(api, postcode=ZONE_A, window="hour")
    assert a and {s["day"] for s in a} == {"2026-10-06", "2026-10-08", "2026-10-10"}
    assert {s["starts_at"][11:16] for s in a} == {"07:00", "08:00", "09:00", "10:00", "11:00"}
    b = _slots(api, postcode=ZONE_B, window="saver")
    assert {s["starts_at"][11:16] for s in b} == {"16:00", "19:00"}
    # No postcode yet: any route day, any time. Staff booking by phone can see every day.
    assert {date.fromisoformat(s["day"]).weekday() for s in _slots(api, window="hour")} == {1, 3, 5}
    assert "2026-10-05" in {s["day"] for s in _slots(api, window="hour", any_day=True)}
    info = api.get("/api/route", params={"postcode": "sw114yw"}).json()
    assert info["zone"] == "A" and info["days"] == "Tuesdays, Thursdays and Saturdays" and info["hours"] == "7am to noon"
    assert api.get("/api/config").json()["routes_on"] is True


def test_zones_off_keeps_every_day(api):
    days = {s["day"] for s in _slots(api, postcode=ZONE_A, window="hour")}
    assert "2026-10-05" in days and "2026-10-07" in days


def test_bookings_off_route_are_refused_for_customers_not_staff(api, client_headers, staff_headers):
    _on(api, staff_headers)
    addr = _address(api, client_headers)
    wednesday = next(s for s in _slots(api, window="saver", any_day=True) if s["day"] == "2026-10-07")
    r = api.post("/api/me/bookings", headers=client_headers,
                 json={"collection": {"template_id": wednesday["template_id"], "day": wednesday["day"]}, "address_id": addr})
    assert r.status_code == 409 and "Between the Commons on Tuesdays, Thursdays and Saturdays, 4pm to 10pm" in r.json()["detail"]
    morning = next(s for s in _slots(api, window="saver", any_day=True) if s["day"] == "2026-10-06" and s["starts_at"][11:13] == "10")
    r = api.post("/api/me/bookings", headers=client_headers,
                 json={"collection": {"template_id": morning["template_id"], "day": morning["day"]}, "address_id": addr})
    assert r.status_code == 409  # zone B is visited in the evening
    evening = next(s for s in _slots(api, window="saver", postcode=ZONE_B) if s["day"] == "2026-10-08")
    r = api.post("/api/me/bookings", headers=client_headers,
                 json={"collection": {"template_id": evening["template_id"], "day": evening["day"]}, "address_id": addr})
    assert r.status_code == 201, r.text
    me = api.get("/api/me", headers=client_headers).json()
    r = api.post(f"/api/staff/clients/{me['id']}/bookings", headers=staff_headers,
                 json={"collection": {"template_id": wednesday["template_id"], "day": wednesday["day"]}, "address_id": addr})
    assert r.status_code == 201, r.text


def test_returns_come_on_the_next_route_day(api, client_headers, staff_headers):
    _on(api, staff_headers)
    _address(api, client_headers)
    # Collected Tuesday evening: back Thursday from 4pm (zone B's hours), not 48 hours later.
    r = api.get("/api/me/earliest-return", headers=client_headers,
                params={"collection_end": "2026-10-06T19:00:00", "postcode": ZONE_B}).json()
    assert r["earliest_return"].startswith("2026-10-08T16:00") and "next route day" in r["text"]
    # Saturday to Tuesday, over the weekend.
    r = api.get("/api/guest/earliest-return", params={"collection_end": "2026-10-10T10:00:00", "postcode": ZONE_A}).json()
    assert r["earliest_return"].startswith("2026-10-13T07:00")
    # No postcode: 48 hours, as before.
    r = api.get("/api/guest/earliest-return", params={"collection_end": "2026-10-06T19:00:00"}).json()
    assert r["earliest_return"].startswith("2026-10-08T19:00")


def test_a_closed_route_day_moves_the_return_to_the_next(api, staff_headers, db_session):
    _on(api, staff_headers)
    from app.models import SlotBlackout
    with db_session() as s:
        s.add(SlotBlackout(day=date(2026, 10, 8), reason="Van service"))
        s.commit()
        assert routes.next_route_start(s, ZONE_A, datetime(2026, 10, 6, 9)) == datetime(2026, 10, 10, 7)


def test_a_zone_can_have_its_own_days(api, staff_headers):
    cfg = api.get("/api/staff/routes", headers=staff_headers).json()
    zones = [{**z, "days": [0, 2, 4]} if z["code"] == "A" else z for z in cfg["zones"]]
    _on(api, staff_headers, zones=zones)
    assert {date.fromisoformat(s["day"]).weekday() for s in _slots(api, postcode=ZONE_A, window="hour")} == {0, 2, 4}
    assert {date.fromisoformat(s["day"]).weekday() for s in _slots(api, postcode=ZONE_B, window="hour")} == {1, 3, 5}


def test_admin_checks_what_it_saves(api, staff_headers):
    cfg = api.get("/api/staff/routes", headers=staff_headers).json()
    twice = [{**z, "sectors": z["sectors"] + ["SW11 4"]} if z["code"] == "B" else z for z in cfg["zones"]]
    r = api.put("/api/staff/routes", headers=staff_headers, json={"zones": twice})
    assert r.status_code == 400 and "SW11 4" in r.json()["detail"]
    bad_time = [{**z, "start": "12:00", "end": "09:00"} if z["code"] == "A" else z for z in cfg["zones"]]
    assert api.put("/api/staff/routes", headers=staff_headers, json={"zones": bad_time}).status_code == 400
    assert api.put("/api/staff/routes", headers=staff_headers, json={"days": []}).status_code == 400
    moved = [{**z, "sectors": [x for x in z["sectors"] if x != "SW11 9"]} for z in cfg["zones"]]
    r = api.put("/api/staff/routes", headers=staff_headers, json={"zones": moved}).json()
    assert r["coverage"]["unassigned"] == ["SW11 9"]


# Provisional days

def _book(db_session, day: date, n: int) -> None:
    """n home collections on a day, from other customers."""
    from app.models import Booking, BookingKind, BookingMode, Client, WindowType
    import secrets
    with db_session() as s:
        for _ in range(n):
            c = Client(email=f"c{secrets.token_hex(4)}@example.com", first_name="C")
            s.add(c)
            s.flush()
            s.add(Booking(client_id=c.id, kind=BookingKind.collection, mode=BookingMode.lave_collects,
                          window_type=WindowType.saver, starts_at=datetime.combine(day, datetime.min.time()).replace(hour=16),
                          ends_at=datetime.combine(day, datetime.min.time()).replace(hour=19)))
        s.commit()


def test_route_days_are_provisional_until_eight_collections(api, staff_headers, db_session):
    _on(api, staff_headers)
    _book(db_session, date(2026, 10, 8), 7)
    _book(db_session, date(2026, 10, 10), 12)
    board = {b["day"]: b for b in api.get("/api/staff/routes", headers=staff_headers).json()["board"]}
    # Tuesday's cut-off (Sunday 6pm) has passed with nothing booked: it isn't taking collections.
    assert board["2026-10-06"]["status"] == "short" and not board["2026-10-06"]["open"]
    assert board["2026-10-08"]["status"] == "provisional" and board["2026-10-08"]["orders"] == 7
    assert board["2026-10-08"]["confirm_by"] == "2026-10-06T18:00:00"
    assert board["2026-10-10"]["status"] == "confirmed" and board["2026-10-10"]["popular"]
    collect = _slots(api, postcode=ZONE_B, window="saver", leg="collection")
    assert {s["day"] for s in collect} == {"2026-10-08", "2026-10-10"}
    assert next(s for s in collect if s["day"] == "2026-10-08")["route_day"]["min_orders"] == 8
    assert "2026-10-06" in {s["day"] for s in _slots(api, postcode=ZONE_B, window="saver")}  # returns can still go
    _book(db_session, date(2026, 10, 8), 1)
    board = {b["day"]: b for b in api.get("/api/staff/routes", headers=staff_headers).json()["board"]}
    assert board["2026-10-08"]["status"] == "confirmed" and not board["2026-10-08"]["popular"]


def test_a_short_day_refuses_collections_unless_run_anyway(api, client_headers, staff_headers):
    _on(api, staff_headers)
    addr = _address(api, client_headers)
    tuesday = next(s for s in _slots(api, window="saver", postcode=ZONE_B) if s["day"] == "2026-10-06")
    body = {"collection": {"template_id": tuesday["template_id"], "day": tuesday["day"]}, "address_id": addr}
    r = api.post("/api/me/bookings", headers=client_headers, json=body)
    assert r.status_code == 409 and "isn't running" in r.json()["detail"]
    _on(api, staff_headers, run_anyway=["2026-10-06"])
    assert api.post("/api/me/bookings", headers=client_headers, json=body).status_code == 201


def test_quiet_day_surcharge_rides_on_the_single_charge(api, client_headers, staff_headers):
    _on(api, staff_headers, quiet_surcharge_pence=200)
    addr = _address(api, client_headers)
    thursday = next(s for s in _slots(api, window="saver", postcode=ZONE_B, leg="collection") if s["day"] == "2026-10-08")
    assert thursday["route_day"]["quiet"] and thursday["route_day"]["surcharge_pence"] == 200
    r = api.post("/api/me/bookings", headers=client_headers,
                 json={"collection": {"template_id": thursday["template_id"], "day": thursday["day"]}, "address_id": addr})
    assert r.status_code == 201, r.text
    assert r.json()["fees_pence"] == 495 + 200
