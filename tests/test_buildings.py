"""Partner buildings (concierge) in app/services/routes.py. Test clock: Monday 5 October 2026, 8am. The building's
postcode is the one _address() adds (SW11 1YF, otherwise zone B: Tue/Thu/Sat evenings)."""
from datetime import datetime

from sqlalchemy import select

from app.models import Booking
from app.services import clock
from tests.test_flow import _address
from tests.test_routes import _on, _slots

HAYDON = {"name": "Haydon Court", "address": "Haydon Way", "postcodes": ["sw11 1yf"], "days": [0, 2],
          "start": "10:00", "end": "13:00", "cutoff_hours": 24, "concierge": "Marco"}


def _building(api, staff_headers, **extra):
    return _on(api, staff_headers, buildings=[{**HAYDON, **extra}])


def test_admin_checks_buildings(api, staff_headers):
    r = api.put("/api/staff/routes", headers=staff_headers, json={"buildings": [{**HAYDON, "postcodes": ["SW11"]}]})
    assert r.status_code == 400 and "full postcode" in r.json()["detail"]
    r = api.put("/api/staff/routes", headers=staff_headers, json={"buildings": [{**HAYDON, "days": []}]})
    assert r.status_code == 400
    saved = _building(api, staff_headers)["buildings"][0]
    assert saved["slug"] == "haydon-court" and saved["postcodes"] == ["SW11 1YF"]


def test_residents_see_the_building_visits_and_cut_off(api, staff_headers):
    _building(api, staff_headers)
    found = _slots(api, window="saver", postcode="SW11 1YF", leg="collection")
    # Monday's 10am visit is inside the 24-hour cut-off; Wednesday's is open, and runs whatever the count.
    assert {(s["day"], s["starts_at"][11:16]) for s in found} == {("2026-10-07", "10:00")}
    assert found[0]["route_day"]["status"] == "confirmed"
    info = api.get("/api/route", params={"postcode": "SW11 1YF"}).json()
    assert info["building"]["name"] == "Haydon Court" and info["days"] == "Mondays and Wednesdays"
    # Neighbours outside the building keep zone B.
    assert api.get("/api/route", params={"postcode": "SW11 1YG"}).json().get("building") is None


def test_leave_at_concierge_and_the_pack_list(api, client_headers, staff_headers, db_session):
    _building(api, staff_headers)
    addr = _address(api, client_headers)
    s = _slots(api, window="saver", postcode="SW11 1YF", leg="collection")[0]
    r = api.post("/api/me/bookings", headers=client_headers, json={
        "collection": {"template_id": s["template_id"], "day": s["day"]}, "address_id": addr, "leave_at_concierge": True})
    assert r.status_code == 201, r.text
    with db_session() as db:
        assert [b.leave_at_concierge for b in db.scalars(select(Booking))] == [True]
    visits = api.get("/api/staff/buildings/haydon-court/visits", headers=staff_headers).json()["visits"]
    wed = next(v for v in visits if v["day"] == "2026-10-07")
    assert wed["stops"][0]["concierge"] and wed["stops"][0]["kind"] == "collection" and wed["stops"][0]["flat"] == "1 Haydon Way"
    # Too late for Wednesday's visit after Tuesday 10am.
    clock.freeze(datetime(2026, 10, 6, 10, 30))
    r = api.post("/api/me/bookings", headers=client_headers, json={
        "collection": {"template_id": s["template_id"], "day": s["day"]}, "address_id": addr})
    assert r.status_code == 409 and "closed 24 hours before" in r.json()["detail"]


def test_resident_sign_up_page(api, staff_headers):
    _building(api, staff_headers)
    r = api.get("/buildings/haydon-court/")
    assert r.status_code == 200 and "LAVE at Haydon Court" in r.text and "Mondays and Wednesdays" in r.text
    assert api.get("/buildings/nowhere/").status_code == 404
