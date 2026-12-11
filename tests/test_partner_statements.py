"""Partner statements (weekly or monthly), invoice reconciliation, paid and locked, the scorecard and partner costs."""
from datetime import date

from app.models import Partner
from app.services import partner_statements
from tests.test_partner_batches import _approved_partner, _inspected_order


def _out_and_back(api, sh, pid, tags, passed=True):
    b = api.post("/api/staff/partner-batches", headers=sh, json={"partner_id": pid}).json()
    url = f"/api/staff/partner-batches/{b['id']}"
    for t in tags:
        api.post(f"{url}/items", headers=sh, json={"tag": t})
    api.post(f"{url}/send", headers=sh)
    api.post(f"{url}/confirm", headers=sh, json={"count": len(tags)})
    for t in tags:
        api.post(f"{url}/scan-back", headers=sh, json={"tag": t})
    b = api.get(url, headers=sh).json()
    for line in b["lines"]:
        api.post(f"{url}/items/{line['id']}/check", headers=sh, json={"passed": passed, "note": "Redo"})
    return api.get(url, headers=sh).json()


def test_statement_from_returned_items_to_paid(api, client_headers, staff_headers, monkeypatch):
    monkeypatch.setattr("app.services.alerts.report", lambda kind, detail: True)
    sh = staff_headers
    pid = _approved_partner(api, sh, vat_registered=True, payment_terms_days=14, invoice_cycle="monthly")
    _, (linen, coat) = _inspected_order(api, client_headers, sh)
    b = _out_and_back(api, sh, pid, [linen, coat])
    coat_line = next(l for l in b["lines"] if l["tag"] == coat)
    burl = f"/api/staff/partner-batches/{b['id']}"
    inc = api.post(f"{burl}/items/{coat_line['id']}/incident", headers=sh,
                   json={"kind": "damage", "description": "Button lost", "credit_pence": 200}).json()["incidents"][0]

    # A credit still being discussed stays off the statement.
    st = api.post("/api/staff/partner-statements", headers=sh, json={"partner_id": pid, "period_start": "2026-10-14"}).json()
    assert (st["period_start"], st["period_end"]) == ("2026-10-01", "2026-10-31")
    assert st["items"] == 2 and st["credits"] == [] and st["unpriced"] == [linen]
    assert st["net_pence"] == 495 and st["vat_pence"] == 99 and st["gross_pence"] == 594 and st["due_on"] == "2026-11-14"

    api.put(f"/api/staff/partner-incidents/{inc['id']}", headers=sh, json={"status": "agreed"})
    url = f"/api/staff/partner-statements/{st['id']}"
    st = api.post(f"{url}/refresh", headers=sh).json()
    assert st["credits_pence"] == 200 and st["net_pence"] == 295 and st["gross_pence"] == 354
    st = api.post(f"{url}/adjustments", headers=sh, json={"label": "Express surcharge", "pence": 100}).json()
    assert st["net_pence"] == 395 and st["gross_pence"] == 474
    assert api.post(f"{url}/adjustments", headers=sh, json={"label": "", "pence": 100}).status_code == 400

    # Their invoice, line by line.
    r = api.put(f"{url}/invoice", headers=sh, json={"invoice_ref": "SF-1041", "invoice_total_pence": 534,
                                                    "lines": f"{coat}, 4.95\n{linen}\t0.50\nLV-ZZZZZZ-09 £0.50"})
    cmp = r.json()["compare"]
    assert cmp["difference_pence"] == 60
    assert {(l["tag"], l["problem"]) for l in cmp["lines"]} == {(linen, "Different amount"), ("LV-ZZZZZZ-09", "Not on our statement")}
    assert api.put(f"{url}/invoice", headers=sh, json={"lines": "nonsense line"}).status_code == 400

    csv = api.get(f"{url}/csv", headers=sh)
    assert csv.headers["content-type"].startswith("text/csv") and coat in csv.text and "Gross" in csv.text

    st = api.post(f"{url}/paid", headers=sh, json={"paid_on": "2026-11-10", "ref": "BACS 88812"}).json()
    assert st["status"] == "paid" and st["paid_on"] == "2026-11-10"
    assert api.post(f"{url}/adjustments", headers=sh, json={"label": "Late", "pence": 100}).status_code == 400
    assert api.post(f"{url}/refresh", headers=sh).status_code == 400
    listing = api.get("/api/staff/partner-statements", headers=sh).json()
    assert listing["statements"][0]["ref"] == st["ref"] and listing["owed_pence"] == 0

    page = api.get(f"/api/staff/partners/{pid}", headers=sh).json()
    month = page["scorecard"][0]
    assert month["items_back"] == 2 and month["on_time_pct"] == 100.0 and month["count_accuracy_pct"] == 100.0
    assert month["incidents"] == 1 and month["cost_pence"] == 495 and page["statements"][0]["status"] == "paid"
    costs = api.get("/api/staff/profit", headers=sh).json()["partner_costs"]
    assert costs["total"]["items"] == 2 and costs["total"]["cost_pence"] == 495


def test_daily_draws_up_weekly_statements_and_reminds(api, db_session, client_headers, staff_headers, monkeypatch):
    alerts = []
    monkeypatch.setattr("app.services.alerts.report", lambda kind, detail: alerts.append(kind) or True)
    sh = staff_headers
    pid = _approved_partner(api, sh, invoice_cycle="weekly", payment_terms_days=0)
    _, (_, coat) = _inspected_order(api, client_headers, sh)
    _out_and_back(api, sh, pid, [coat], passed=False)  # failed quality check still counts: it was cleaned
    with db_session() as s:
        p = s.get(Partner, pid)
        assert partner_statements.period(p, date(2026, 10, 7)) == (date(2026, 10, 5), date(2026, 10, 11))
        assert partner_statements.daily(s, date(2026, 10, 9)) == {"drawn": [], "reminded": []}  # week not over
        out = partner_statements.daily(s, date(2026, 10, 12))
        assert len(out["drawn"]) == 1 and out["reminded"] == out["drawn"]  # due on the 11th: payment reminder too
        assert partner_statements.daily(s, date(2026, 10, 13)) == {"drawn": [], "reminded": []}
    assert any("ready" in a for a in alerts) and any("due" in a for a in alerts)

    # Operators never see statements or partner costs.
    with db_session() as s:
        from app.models import StaffRole, StaffUser
        s.query(StaffUser).first().role = StaffRole.operator
        s.commit()
    assert api.get("/api/staff/partner-statements", headers=sh).status_code == 403
    page = api.get(f"/api/staff/partners/{pid}", headers=sh).json()
    assert "statements" not in page and "cost_pence" not in page["scorecard"][0]
    assert "partner_costs" not in api.get("/api/staff/profit", headers=sh).json()
