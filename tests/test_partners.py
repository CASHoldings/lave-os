"""Outsourcing partners (Admin → Partners): profiles, onboarding, hybrid pricing and expiry reminders."""
from datetime import date

import pytest

from app.models import Partner, PartnerRole, PartnerStatus, Service, ServiceCategory
from app.services import partners


def _service(s, code="coat", price=1800, category="Coats"):
    svc = Service(code=code, name=f"{code.title()} clean", category=ServiceCategory.clean,
                  price_pence=price, product_category=category)
    s.add(svc)
    s.commit()
    return svc


def _partner(s, **kw):
    p = Partner(name=kw.pop("name", "SoFresh"), role=kw.pop("role", PartnerRole.primary), **kw)
    s.add(p)
    s.commit()
    return p


def test_hybrid_pricing_order(db_session):
    with db_session() as s:
        coat = _service(s)
        shirt = _service(s, "shirt", 450, "Shirts")
        suit = _service(s, "suit", 2400, "Suits")
        p = _partner(s, percent_bp=2750)
        assert partners.cost(p, coat, coat.price_pence) == {"pence": 495, "basis": "percent", "detail": "27.5% of £18.00"}
        partners.add_rate(s, p, None, "Shirts", 140, "admin")
        partners.add_rate(s, p, suit.id, "", 950, "admin")
        assert partners.cost(p, shirt, shirt.price_pence)["pence"] == 140
        assert partners.cost(p, suit, suit.price_pence)["basis"] == "service_rate"
        assert partners.cost(p, suit, suit.price_pence, quote_pence=2000)["basis"] == "quote"
        partners.add_rate(s, p, suit.id, "", 900, "admin")  # same service again: the rate is updated, not doubled
        assert len(p.rates) == 2 and partners.cost(p, suit, 2400)["pence"] == 900
        assert partners.cost(_partner(s, name="New"), coat, 1800)["basis"] == "none"


def test_cannot_approve_until_onboarding_is_done(db_session):
    with db_session() as s:
        p = _partner(s, role=PartnerRole.secondary, status=PartnerStatus.onboarding)
        assert "activation" in partners.steps(p)
        with pytest.raises(partners.PartnerError, match="Finish onboarding"):
            partners.set_status(s, p, "approved", "admin")
        for step in partners.steps(p):
            partners.tick(s, p, step, True, "admin")
        partners.set_status(s, p, "approved", "admin")
        assert partners.can_receive(p) and any("approved" in l.text for l in p.log)
        primary = _partner(s, name="P2")
        assert "activation" not in partners.steps(primary)


def test_expiry_reminder_once(db_session, monkeypatch):
    sent = []
    monkeypatch.setattr("app.services.alerts.report", lambda kind, detail: sent.append(kind) or True)
    with db_session() as s:
        p = _partner(s, insurance_expires=date(2026, 10, 20))
        partners.add_document(s, p, "Signed schedule", "https://drive.google.com/x", "2027-06-01", "admin")
        assert [e["what"] for e in partners.expiring(s, date(2026, 10, 5))] == ["Insurance"]
        assert partners.remind_expiring(s, date(2026, 10, 5)) == 1
        assert partners.remind_expiring(s, date(2026, 10, 6)) == 0
        assert sent and "insurance" in sent[0]


def test_staff_api_and_commercial_terms_hidden_from_operators(api, db_session, staff_headers):
    r = api.post("/api/staff/partners", headers=staff_headers, json={"name": "Orange Dry Cleaning", "role": "secondary"})
    assert r.status_code == 201
    pid = r.json()["id"]
    r = api.put(f"/api/staff/partners/{pid}", headers=staff_headers,
                json={"percent_bp": 2500, "invoice_cycle": "weekly", "turnaround_days": 3,
                      "contacts": [{"name": "Ali", "phone": "07700 900000"}, {"name": ""}], "accepts": "Dry cleaning, Shirts"})
    body = r.json()
    assert body["percent_bp"] == 2500 and body["invoice_cycle"] == "weekly"
    assert body["contacts"] == [{"name": "Ali", "role": "", "phone": "07700 900000", "email": ""}]
    assert body["accepts"] == ["Dry cleaning", "Shirts"]
    assert api.put(f"/api/staff/partners/{pid}", headers=staff_headers, json={"invoice_cycle": "daily"}).status_code == 400
    assert api.put(f"/api/staff/partners/{pid}/status", headers=staff_headers, json={"status": "approved"}).status_code == 400
    r = api.post(f"/api/staff/partners/{pid}/documents", headers=staff_headers, json={"title": "Insurance", "url": "ftp://x"})
    assert r.status_code == 400
    r = api.post(f"/api/staff/partners/{pid}/log", headers=staff_headers, json={"text": "Called Ali about capacity"})
    assert r.json()["log"][0]["text"] == "Called Ali about capacity"
    listing = api.get("/api/staff/partners", headers=staff_headers).json()
    assert listing["partners"][0]["name"] == "Orange Dry Cleaning"

    with db_session() as s:
        from app.models import StaffRole, StaffUser
        op = s.query(StaffUser).first()
        op.role = StaffRole.operator
        s.commit()
    view = api.get(f"/api/staff/partners/{pid}", headers=staff_headers).json()
    assert "percent_bp" not in view and "rate_card" not in view and view["turnaround_days"] == 3
    # an operator can update the profile but not the terms
    api.put(f"/api/staff/partners/{pid}", headers=staff_headers, json={"percent_bp": 9000, "cutoff": "10:00"})
    with db_session() as s:
        p = s.get(Partner, pid)
        assert p.percent_bp == 2500 and p.cutoff == "10:00"
    assert api.post(f"/api/staff/partners/{pid}/rates", headers=staff_headers,
                    json={"category": "Shirts", "price_pence": 100}).status_code == 403
