"""Membership allowances applied at check-in (app/services/allowance.py)."""
from datetime import date

from sqlalchemy import select

from app.models import Client, Membership, MembershipPlan, MembershipStatus, Order, Service
from app.services import allowance, plan
from tests.test_gaps import _book as _book_only


def _book(api, client_headers, staff_headers):
    """A booking whose collection is done, so staff can add items."""
    order = _book_only(api, client_headers)
    coll = next(b for b in order["bookings"] if b["kind"] == "collection")
    api.patch(f"/api/staff/bookings/{coll['id']}", headers=staff_headers, json={"status": "completed"})
    return order


def _member(api, client_headers, db_session, tier):
    api.get("/api/me", headers=client_headers)
    with db_session() as db:
        c = db.scalar(select(Client))
        db.add(Membership(client_id=c.id, plan=MembershipPlan(tier), status=MembershipStatus.active))
        db.commit()


def _svc(db_session, name):
    with db_session() as db:
        return db.scalar(select(Service).where(Service.name == name)).id


def _add(api, staff_headers, order_id, service_id, desc="Item"):
    r = api.post(f"/api/staff/orders/{order_id}/items", headers=staff_headers, json={"description": desc, "service_id": service_id})
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_kinds():
    assert allowance.kind_of(Service(name="Medium bag (up to 6 kg)", product_category="Wash & fold bags")) == "bag"
    assert allowance.kind_of(Service(name="Seam repair", product_category="Repairs")) == "repair"
    assert allowance.kind_of(Service(name="Bed set, double (sheet, cover, 2 pillowcases)", product_category="Bed linen")) == "bedding"
    assert allowance.kind_of(Service(name="Duvet cover, double", product_category="Bed linen")) is None
    assert allowance.kind_of(Service(name="Coat, long", product_category="Coats")) is None


def test_essence_bag_free_once_a_month(api, client_headers, staff_headers, db_session):
    _member(api, client_headers, db_session, "essence")
    order = _book(api, client_headers, staff_headers)
    medium = _svc(db_session, "Medium bag (up to 6 kg)")
    o = _add(api, staff_headers, order["id"], medium, "Laundry")
    first = o["items"][-1]
    assert first["price_pence"] == 0 and first["allowance_pence"] == 2699 and first["allowance_kind"] == "bag"
    # Covered value still counts towards the minimum order.
    assert o["minimum_top_up_pence"] == max(0, o["minimum_pence"] - 2699)
    o = _add(api, staff_headers, order["id"], medium, "Second bag")
    second = o["items"][-1]
    assert second["price_pence"] == 2699 and second["allowance_pence"] == 0


def test_larger_bag_pays_the_difference_and_repairs_are_capped(api, client_headers, staff_headers, db_session):
    _member(api, client_headers, db_session, "elevate")
    order = _book(api, client_headers, staff_headers)
    o = _add(api, staff_headers, order["id"], _svc(db_session, "Large bag (up to 8 kg)"))
    assert o["items"][-1]["price_pence"] == 3999 - 2699
    o = _add(api, staff_headers, order["id"], _svc(db_session, "Seam repair"))
    assert o["items"][-1]["price_pence"] == 0 and o["items"][-1]["allowance_kind"] == "repair"
    o = _add(api, staff_headers, order["id"], _svc(db_session, "Seam repair"))
    assert o["items"][-1]["price_pence"] == 1899  # Elevate: one repair a month


def test_non_members_and_other_items_pay_full_price(api, client_headers, staff_headers, db_session):
    order = _book(api, client_headers, staff_headers)
    o = _add(api, staff_headers, order["id"], _svc(db_session, "Medium bag (up to 6 kg)"))
    assert o["items"][-1]["price_pence"] == 2699 and o["items"][-1]["allowance_pence"] == 0


def test_changing_service_or_price_reapplies(api, client_headers, staff_headers, db_session):
    _member(api, client_headers, db_session, "eclat")
    order = _book(api, client_headers, staff_headers)
    o = _add(api, staff_headers, order["id"], _svc(db_session, "Coat, long"), "Bag really")
    item = o["items"][-1]
    assert item["allowance_pence"] == 0
    o = api.patch(f"/api/staff/items/{item['id']}", headers=staff_headers,
                  json={"service_id": _svc(db_session, "Medium bag (up to 6 kg)")}).json()
    item = next(i for i in o["items"] if i["id"] == item["id"])
    assert item["price_pence"] == 0 and item["allowance_pence"] == 2699
    # A price typed by hand is what the member pays.
    o = api.patch(f"/api/staff/items/{item['id']}", headers=staff_headers, json={"price_pence": 500}).json()
    item = next(i for i in o["items"] if i["id"] == item["id"])
    assert item["price_pence"] == 500 and item["allowance_pence"] == 0


def test_plan_vs_actual_counts_real_use(api, client_headers, staff_headers, db_session):
    _member(api, client_headers, db_session, "essence")
    order = _book(api, client_headers, staff_headers)
    _add(api, staff_headers, order["id"], _svc(db_session, "Medium bag (up to 6 kg)"))
    with db_session() as db:
        o_created = db.get(Order, order["id"]).created_at
        first = date(o_created.year, o_created.month, 1)
        end = date(first.year + first.month // 12, first.month % 12 + 1, 1)
        a = plan.actual(db, first, end)
    assert a["allowance_items"] == 1
    assert a["allowance_use"] is not None and a["allowance_use"] > 0
    assert "allowance_use" in plan.METRIC_LABELS and "booked_share" not in plan.METRIC_LABELS
