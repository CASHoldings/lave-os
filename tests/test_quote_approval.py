"""The client approves or declines a changed order or a quote by link, instead of a call (services/quote_approval.py)."""
import re

from sqlalchemy import select

from app.models import Service
from app.services import mailer
from tests.test_billing import _book, _list, _review, _service, stripe_on  # noqa: F401


def _on_hold(api, client_headers, staff_headers, db_session, quote_price=1000):
    knit = _service(db_session, "Knitwear, light")  # £12.99
    with db_session() as db:
        quote = db.scalar(select(Service.id).where(Service.sale_mode == "quote", Service.active.is_(True)))
    _list(api, (knit, 3), (quote, 1))  # £38.97 + £4.95 Saver paid at booking
    o = _book(api, client_headers).json()
    r = _review(api, staff_headers, o["id"], [(knit, None)] * 3 + [(quote, quote_price)])
    assert r["status"] == "awaiting_customer_call"
    return o


def _send(api, staff_headers, oid):
    mailer.OUTBOX.clear()
    r = api.post(f"/api/staff/orders/{oid}/approval-link", headers=staff_headers)
    assert r.status_code == 200, r.text
    mail = mailer.last_to("client@example.com")
    assert "approve the price" in mail["subject"]
    path = re.search(r"/quote/[^/\s\"]+/", mail["text"]).group(0)
    assert r.json()["approval_url"].endswith(path) and "Approval link emailed" in r.json()["call_notes"]
    return path


def test_approve_by_link_charges_and_moves_on(api, client_headers, staff_headers, db_session, stripe_on):
    o = _on_hold(api, client_headers, staff_headers, db_session)
    path = _send(api, staff_headers, o["id"])
    api.cookies.clear()  # the client needs no sign-in
    page = api.get(path).text
    assert "Please approve the price" in page and "quoted £10" in page and "charge £10.00" in page
    r = api.post(path, data={"decision": "approve"}, follow_redirects=False)
    assert r.status_code == 303
    order = api.get(f"/api/staff/orders/{o['id']}", headers=staff_headers).json()
    assert order["status"] == "inspected" and order["balance_pence"] == 0 and "Approved by the client" in order["call_notes"]
    assert stripe_on.created[-1].params["amount"] == 1000
    assert "Thank you, approved" in api.get(path).text  # opening it again is harmless
    assert api.post(path, data={"decision": "approve"}, follow_redirects=False).status_code == 303
    assert len([c for c in stripe_on.created if c.params["amount"] == 1000]) == 1


def test_decline_keeps_the_order_on_hold_with_the_reason(api, client_headers, staff_headers, db_session, stripe_on):
    o = _on_hold(api, client_headers, staff_headers, db_session)
    path = _send(api, staff_headers, o["id"])
    charges = len(stripe_on.created)
    api.post(path, data={"decision": "decline", "reason": "Too much, please return it"})
    order = api.get(f"/api/staff/orders/{o['id']}", headers=staff_headers).json()
    assert order["status"] == "awaiting_customer_call" and "Declined by the client (link): Too much" in order["call_notes"]
    assert len(stripe_on.created) == charges
    assert "You declined this price" in api.get(path).text  # and can still change their mind


def test_a_link_stops_working_when_staff_change_the_order(api, client_headers, staff_headers, db_session, stripe_on):
    o = _on_hold(api, client_headers, staff_headers, db_session)
    path = _send(api, staff_headers, o["id"])
    from app.models import Garment
    with db_session() as db:  # staff re-price the quoted piece after sending
        g = db.scalars(select(Garment).where(Garment.order_id == o["id"])).all()[-1]
        g.price_pence = 1500
        db.commit()
    assert "Nothing to approve here now" in api.get(path).text
    api.post(path, data={"decision": "approve"})
    assert api.get(f"/api/staff/orders/{o['id']}", headers=staff_headers).json()["status"] == "awaiting_customer_call"
    # Agreed on the phone instead: the old link has nothing left to approve.
    api.post(f"/api/staff/orders/{o['id']}/status", headers=staff_headers, json={"status": "inspected", "note": "Agreed £15"})
    assert "Nothing to approve here now" in api.get(path).text


def test_bad_links_and_wrong_status(api, client_headers, staff_headers, db_session, stripe_on):
    assert "can't open this link" in api.get("/quote/not-a-token/").text
    knit = _service(db_session, "Knitwear, light")
    _list(api, (knit, 4))
    o = _book(api, client_headers).json()
    _review(api, staff_headers, o["id"], [(knit, None)] * 4)  # matches the booking: no approval needed
    assert api.post(f"/api/staff/orders/{o['id']}/approval-link", headers=staff_headers).status_code == 409
    assert api.post(f"/api/staff/orders/{o['id']}/approval-link").status_code in (401, 403)
