"""Reserve a slot, shop, then check out (Stanley, 14 Dec 2026): the chosen slot is kept for a while (30 minutes from 15 Dec,
with "Need more time? +15 minutes")."""
from datetime import timedelta

from app.models import SlotTemplate
from app.services import clock
from tests.test_flow import _address, _slots


def _one_place(db_session, template_id):
    with db_session() as db:
        db.get(SlotTemplate, template_id).capacity = 1
        db.commit()


def _pick(api, window="saver"):
    return next(s for s in _slots(api, window=window) if s["available"] and s["day"] == "2026-10-06")


def _remaining(api, slot, window="saver"):
    return next(s for s in _slots(api, window=window) if s["template_id"] == slot["template_id"] and s["day"] == slot["day"])


def test_a_held_slot_is_kept_then_released(api, db_session):
    slot = _pick(api)
    _one_place(db_session, slot["template_id"])
    r = api.post("/api/hold", json={"collection": {"template_id": slot["template_id"], "day": slot["day"]}})
    assert r.status_code == 200, r.text
    assert r.json()["legs"][0]["leg"] == "collection" and api.get("/api/hold").status_code == 200
    token = api.cookies.get("lave_hold")
    assert _remaining(api, slot)["available"]  # still free for the person holding it
    api.cookies.clear()
    assert not _remaining(api, slot)["available"]  # taken for everyone else
    again = api.post("/api/hold", json={"collection": {"template_id": slot["template_id"], "day": slot["day"]}})
    assert again.status_code == 409
    api.cookies.clear()
    clock.freeze(clock.local_now() + timedelta(minutes=31))
    assert _remaining(api, slot)["available"]  # the 30 minutes are up
    api.cookies.set("lave_hold", token)
    assert api.get("/api/hold").status_code == 404


def test_booking_the_held_slot_turns_the_hold_into_the_booking(api, client_headers, db_session):
    slot = _pick(api)
    _one_place(db_session, slot["template_id"])
    assert api.post("/api/hold", json={"collection": {"template_id": slot["template_id"], "day": slot["day"]}}).status_code == 200
    b = api.post("/api/me/bookings", headers=client_headers, json={
        "collection": {"template_id": slot["template_id"], "day": slot["day"]}, "address_id": _address(api, client_headers)})
    assert b.status_code == 201, b.text
    assert api.get("/api/hold").status_code == 404 and not api.cookies.get("lave_hold")


def test_dropping_a_hold_frees_the_slot(api, db_session):
    slot = _pick(api)
    _one_place(db_session, slot["template_id"])
    api.post("/api/hold", json={"collection": {"template_id": slot["template_id"], "day": slot["day"]}})
    assert api.delete("/api/hold").status_code == 200
    api.cookies.clear()
    assert _remaining(api, slot)["available"]



def test_something_else_to_quote_is_on_the_price_list(api, db_session):
    from sqlalchemy import select
    from app.models import Service
    from app.services import repository
    with db_session() as db:
        repository.load_repository(db)
        item = db.scalar(select(Service).where(Service.name == repository.QUOTE_IT))
        assert item and item.sale_mode == "quote" and item.price_pence == 0 and item.show_online
        db.delete(item)
        db.commit()
        assert repository.add_new_items(db) == 1 and repository.add_new_items(db) == 0
    assert "We'll quote" in api.get("/atelier/prices/").text


def test_minimum_spend_is_40(api):
    from app.services import repository
    assert repository.MINIMUM_DEFAULTS["home_minimum_pence"] == 4000


def test_price_faq_one_answer_for_minimum_and_delivery(api):
    """No free-collection threshold; drop-offs carry no charge (Stanley, 15 Dec 2026)."""
    page = api.get("/atelier/prices/").text
    assert "Is there a minimum order, and what does delivery cost?" in page
    assert "Collection and return in a 3-hour Saver window is £4.95, and a one-hour window is £6.95." in page
    assert ("Members dropping off at a LAVE atelier need £40, collect their pieces from the same atelier once they're "
            "ready, and there's no collection or delivery charge.") in page
    assert "free on orders from" not in page and "delivery free" not in page


def test_live_terms_and_price_boxes_follow_the_40_minimum(api, db_session):
    from sqlalchemy import select
    from app.models import PageContent
    from app.services import content
    with db_session() as db:
        page = db.scalar(select(PageContent).where(PageContent.path == "/policies/terms/"))
        page.body = (page.body.replace("must come to at least £40.", "must come to at least £45.")
                     .replace("Our bundles can", "Our curated packs can")
                     .replace("we charge the minimum.\n", "we charge the minimum, and Saver collection and delivery stays free.\n")
                     .replace("Saver collection and delivery is £4.95.",
                              "Saver collection and delivery is free on every home collection that meets the £45 minimum.")
                     .replace("the minimum is also £40.", "the minimum is £20.")
                     .replace("    - Atelier drop-offs: no collection or delivery charge, as you collect your pieces from the atelier.\n", "")
                     .replace("drop items off at a LAVE atelier and collect them there once they're ready.\n",
                              "drop items off at a LAVE atelier.\n"))
        db.commit()
        assert content.update_policies(db) == 7
        assert content.update_policies(db) == 0
    terms = api.get("/policies/terms/").text
    assert "at least £40." in terms and "curated packs" not in terms and "Last updated 15 December 2026" in terms
    assert "stays free" not in terms and "Saver collection and delivery is £4.95. A one-hour" in terms
    assert "the minimum is also £40." in terms and terms.count("Atelier drop-offs: no collection or delivery charge, as you collect") == 1
    assert terms.count("collect them there once they're ready") == 1
    page = api.get("/atelier/prices/").text
    assert "Minimum order £40" in page and "delivery free" not in page and "packs of 5" not in page


def test_fee_says_it_covers_collection_and_return(api):
    """£40 minimum, £4.95 Saver: wherever the fee shows, it covers both legs (Stanley, 15 Dec 2026)."""
    prices = api.get("/atelier/prices/").text
    assert "is £4.95, one charge for both" in prices
    from app.models import Order
    from app.services import delivery
    assert delivery.charge_text(Order(fees_pence=495)) == "£4.95, one charge for both collection and return"


def test_need_more_time_adds_fifteen_minutes_near_the_end(api, staff_headers):
    slot = _pick(api)
    first = api.post("/api/hold", json={"collection": {"template_id": slot["template_id"], "day": slot["day"]}}).json()
    assert first["expires_at"].startswith("2026-10-05T08:30")
    r = api.post("/api/hold/extend")
    assert r.status_code == 409 and "less than 15 minutes" in r.json()["detail"]  # too early
    clock.freeze(clock.local_now() + timedelta(minutes=20))
    r = api.post("/api/hold/extend")
    assert r.status_code == 200 and r.json()["expires_at"].startswith("2026-10-05T08:45")
    clock.freeze(clock.local_now() + timedelta(minutes=20))
    assert api.get("/api/hold").status_code == 200  # 08:40, still held
    # Admin sets both lengths.
    r = api.put("/api/staff/delivery-settings", headers=staff_headers, json={"hold_minutes": 45, "hold_extra_minutes": 10})
    assert r.status_code == 200 and r.json()["hold_minutes"] == 45
    cfg = api.get("/api/config").json()
    assert cfg["hold_minutes"] == 45 and cfg["hold_extra_minutes"] == 10
