"""Partner batches: packing, sending, the manifest (tags only), scan back, quality check, rework and incidents."""
from datetime import date

from app.models import Partner, PartnerStatus
from app.services import partner_batches
from tests.test_documents import _counted_unpaid_order


def _approved_partner(api, sh, name="SoFresh", **terms) -> int:
    pid = api.post("/api/staff/partners", headers=sh, json={"name": name, "role": "primary"}).json()["id"]
    api.put(f"/api/staff/partners/{pid}", headers=sh, json={
        "percent_bp": 2750, "turnaround_days": 2, "accepts": [],
        "contacts": [{"name": "Bassam", "email": "bassam@sofresh.example"}], **terms})
    for step in api.get(f"/api/staff/partners/{pid}", headers=sh).json()["checklist"]:
        api.put(f"/api/staff/partners/{pid}/checklist/{step['key']}", headers=sh, json={"done": True})
    assert api.put(f"/api/staff/partners/{pid}/status", headers=sh, json={"status": "approved"}).status_code == 200
    return pid


def _inspected_order(api, ch, sh):
    o = _counted_unpaid_order(api, ch, sh)
    api.post(f"/api/staff/orders/{o['id']}/items", headers=sh, json={"description": "Wool coat", "price_pence": 1800})
    api.post(f"/api/staff/orders/{o['id']}/status", headers=sh, json={"status": "inspected"})
    tags = [i["tag_code"] for i in api.get(f"/api/staff/orders/{o['id']}", headers=sh).json()["items"]]
    return o, tags


def test_batch_out_and_back(api, client_headers, staff_headers, monkeypatch):
    alerts = []
    monkeypatch.setattr("app.services.alerts.report", lambda kind, detail: alerts.append(kind) or True)
    sh = staff_headers
    pid = _approved_partner(api, sh)
    o, (linen, coat) = _inspected_order(api, client_headers, sh)

    listing = api.get("/api/staff/partner-batches", headers=sh).json()
    assert listing["suggested_partner_id"] == pid
    assert {e["tag"] for e in api.get("/api/staff/partner-batches/eligible", headers=sh).json()} >= {linen, coat}

    b = api.post("/api/staff/partner-batches", headers=sh, json={"partner_id": pid}).json()
    assert b["status"] == "draft" and b["due_on"] == "2026-10-07"  # Monday + 2 working days
    url = f"/api/staff/partner-batches/{b['id']}"
    b = api.post(f"{url}/bags", headers=sh, json={"seal": "559201"}).json()
    bag = b["bags"][0]["code"]
    assert bag == f"{b['ref']}-B1"
    assert api.post(f"{url}/items", headers=sh, json={"tag": linen, "bag": bag}).status_code == 201
    r = api.post(f"{url}/items", headers=sh, json={"tag": linen})
    assert r.status_code == 400 and "already in this batch" in r.json()["detail"]
    assert api.post(f"{url}/items", headers=sh, json={"tag": "NOPE"}).status_code == 400
    b = api.post(f"{url}/items", headers=sh, json={"tag": coat, "instructions": "Wine stain, left cuff"}).json()
    assert b["items"] == 2 and b["warnings"] == []

    b = api.post(f"{url}/send", headers=sh).json()
    assert b["status"] == "sent" and b["counts"] == {"at_partner": 2}
    costs = {l["tag"]: (l["cost_pence"], l["cost_basis"]) for l in b["lines"]}
    assert costs[coat] == (495, "27.5% of £18.00") and costs[linen] == (None, "No rate agreed yet")  # unpriced, no service
    assert api.post(f"{url}/items", headers=sh, json={"tag": coat}).status_code == 400  # sent: can't change

    # What the partner sees: tags and care details, never the client or the order.
    m = b["manifest"]
    text = partner_batches.manifest_text(m)
    for secret in ("client@example.com", "Haydon", "SW11", "order_ref"):  # tags carry the order ref, nothing more
        assert secret not in text and secret not in str(m)
    assert m["bags"][0]["seal"] == "559201" and [x["tag"] for x in m["bags"][0]["items"]] == [linen]
    assert m["loose"][0]["instructions"] == "Wine stain, left cuff"
    r = api.post(f"{url}/email", headers=sh)
    from app.services import mailer
    assert mailer.OUTBOX[0]["to"] == "bassam@sofresh.example" and b["ref"] in mailer.OUTBOX[0]["subject"]

    # The client still just sees "in care", with no partner named anywhere.
    mine = api.get(f"/api/me/orders/{o['ref']}", headers=client_headers)
    assert mine.status_code == 200 and "SoFresh" not in mine.text and b["ref"] not in mine.text

    b = api.post(f"{url}/confirm", headers=sh, json={"count": 1}).json()
    assert b["mismatch"] and any("mismatch" in a for a in alerts)

    b = api.post(f"{url}/scan-back", headers=sh, json={"tag": coat.lower()}).json()
    assert b["status"] == "sent" and b["outstanding"] == 1
    assert api.post(f"{url}/scan-back", headers=sh, json={"tag": coat}).status_code == 400  # already back
    tag_page = api.get(f"/api/staff/tags/{coat}", headers=sh).json()
    assert tag_page["piece"]["stage"] == "quality_check" and tag_page["partner"]["status"] == "back"
    b = api.post(f"{url}/scan-back", headers=sh, json={"tag": linen}).json()
    assert b["status"] == "back"

    lines = {l["tag"]: l for l in b["lines"]}
    assert api.post(f"{url}/items/{lines[coat]['id']}/check", headers=sh, json={"passed": False}).status_code == 400  # say why
    api.post(f"{url}/items/{lines[coat]['id']}/check", headers=sh, json={"passed": False, "note": "Stain still visible"})
    b = api.post(f"{url}/items/{lines[linen]['id']}/check", headers=sh, json={"passed": True}).json()
    assert {l["tag"]: l["status"] for l in b["lines"]} == {linen: "passed", coat: "rework"}
    assert api.get(f"/api/staff/tags/{linen}", headers=sh).json()["piece"]["stage"] == "ready"
    assert api.get(f"/api/staff/tags/{coat}", headers=sh).json()["piece"]["stage"] == "in_care"

    # Rework goes back free when it was the partner's fault, and the manifest says what failed.
    b2 = api.post("/api/staff/partner-batches", headers=sh, json={"partner_id": pid}).json()
    url2 = f"/api/staff/partner-batches/{b2['id']}"
    api.post(f"{url2}/items", headers=sh, json={"tag": coat})
    b2 = api.post(f"{url2}/send", headers=sh).json()
    line = b2["lines"][0]
    assert line["rework"] and line["cost_pence"] == 0 and "free" in line["cost_basis"]
    assert b2["manifest"]["loose"][0]["rework_note"] == "Stain still visible"

    # Lost at the partner: an incident; its credit counts only once agreed.
    r = api.post(f"{url2}/items/{line['id']}/incident", headers=sh, json={"kind": "loss", "description": "Not returned"})
    assert r.status_code == 201
    b2 = r.json()
    assert b2["status"] == "back" and b2["lines"][0]["status"] == "incident"
    inc = b2["incidents"][0]
    assert api.put(f"/api/staff/partner-incidents/{inc['id']}", headers=sh, json={"status": "agreed"}).status_code == 400
    r = api.put(f"/api/staff/partner-incidents/{inc['id']}", headers=sh, json={"credit_pence": 18000, "status": "agreed"})
    assert r.json()["status"] == "agreed" and r.json()["agreed_at"]
    page = api.get(f"/api/staff/partners/{pid}", headers=sh).json()
    assert len(page["batches"]) == 2 and page["incidents"][0]["kind"] == "loss"


def test_only_approved_partners_and_overdue_alerts(api, db_session, client_headers, staff_headers, monkeypatch):
    alerts = []
    monkeypatch.setattr("app.services.alerts.report", lambda kind, detail: alerts.append(kind) or True)
    sh = staff_headers
    pending = api.post("/api/staff/partners", headers=sh, json={"name": "Orange", "role": "secondary"}).json()["id"]
    r = api.post("/api/staff/partner-batches", headers=sh, json={"partner_id": pending})
    assert r.status_code == 400 and "isn't approved" in r.json()["detail"]

    pid = _approved_partner(api, sh, accepts=["Shirts"], turnaround_days=5, express_days=1)
    _, (linen, _) = _inspected_order(api, client_headers, sh)
    b = api.post("/api/staff/partner-batches", headers=sh, json={"partner_id": pid}).json()
    assert b["due_on"] == "2026-10-12"  # 5 working days skips the weekend
    url = f"/api/staff/partner-batches/{b['id']}"
    assert api.put(url, headers=sh, json={"express": True}).json()["due_on"] == "2026-10-06"
    assert api.post(f"{url}/send", headers=sh).status_code == 400  # empty
    api.post(f"{url}/items", headers=sh, json={"tag": linen})
    api.post(f"{url}/send", headers=sh)

    with db_session() as s:
        assert partner_batches.due(s, date(2026, 10, 6))["due_today"][0]["outstanding"] == 1
        assert partner_batches.remind_overdue(s, date(2026, 10, 7)) == 1
        assert partner_batches.remind_overdue(s, date(2026, 10, 8)) == 0
    assert any("overdue" in a for a in alerts)
    listing = api.get("/api/staff/partners", headers=sh).json()["partners"]
    assert next(p for p in listing if p["id"] == pid)["at_partner"] == 1

    # Operators run batches but don't see costs; pausing a partner stops new batches.
    with db_session() as s:
        from app.models import StaffRole, StaffUser
        s.query(StaffUser).first().role = StaffRole.operator
        s.commit()
    view = api.get(url, headers=sh).json()
    assert "cost_pence" not in view and "cost_pence" not in view["lines"][0]
    with db_session() as s:
        s.get(Partner, pid).status = PartnerStatus.paused
        s.commit()
    assert api.post("/api/staff/partner-batches", headers=sh, json={"partner_id": pid}).status_code == 400
    assert api.get("/api/staff/dashboard", headers=sh).json()["partners"]["due_today"] == []


def test_tag_page_scans_keep_the_batch_in_step(api, client_headers, staff_headers):
    sh = staff_headers
    pid = _approved_partner(api, sh)
    _, (linen, coat) = _inspected_order(api, client_headers, sh)
    b = api.post("/api/staff/partner-batches", headers=sh, json={"partner_id": pid}).json()
    url = f"/api/staff/partner-batches/{b['id']}"
    api.post(f"{url}/items", headers=sh, json={"tag": coat})
    api.post(f"{url}/send", headers=sh)
    piece = api.get(f"/api/staff/tags/{coat}", headers=sh).json()["piece"]
    piece = api.post(f"/api/staff/items/{piece['garment']['id']}/move", headers=sh, json={"to": "quality_check"}).json()
    b = api.get(url, headers=sh).json()
    assert b["status"] == "back" and b["lines"][0]["status"] == "back"
    api.post(f"/api/staff/items/{piece['garment']['id']}/move", headers=sh, json={"to": "ready"})
    assert api.get(url, headers=sh).json()["lines"][0]["status"] == "passed"
