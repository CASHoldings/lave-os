"""Plan vs actual: plan versions from the planning model, comparisons, the watchlist and the launch gate."""
from datetime import date, datetime

import pytest

from app.models import Client, Membership, MembershipPlan, MembershipStatus, PlanWatch
from app.services import mailer, plan, profit
from tests.conftest import NOW


@pytest.fixture(autouse=True)
def _clean():
    mailer.OUTBOX.clear()


def test_plan_v1_matches_the_planning_model():
    """The same figures as the Google Sheet's Monthly plan tab (11 December 2026)."""
    m = plan.monthly(plan.DEFAULTS)
    assert m[0]["label"] == "Jan 2027"
    assert m[0]["members"] == {"essence": 25, "elevate": 10, "eclat": 5, "total": 40}
    assert m[0]["membership_margin_pence"] == 101500
    assert m[0]["contribution_pence"] == 318810
    # 7 route days a month, not 9 (Stanley, 11 December 2026): gate 2 passes at 8.6 paid orders a route day.
    assert m[0]["route_days"] == 7 and m[0]["route_cost_pence"] == -115500 and m[-1]["route_days"] == 8
    assert m[0]["one_hour_cost_pence"] == -27783
    assert round(m[0]["operating_profit_pence"] / 100) == 405
    assert round(m[1]["operating_profit_pence"] / 100) == 844
    assert round(sum(x["operating_profit_pence"] for x in m) / 100) == 33924
    assert m[0]["orders_per_route_day"] == 8.6 and m[0]["committed_margin_pence"] == 137760


def test_page_starts_plan_v1_and_compares(api, staff_headers):
    r = api.get("/api/staff/plan", headers=staff_headers)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["live"]["number"] == 1 and p["live"]["drivers"]["margin_pct"] == 55
    assert len(p["months"]) == 12 and p["compare"]["plan_starts"] == "2027-01-01"
    assert len(p["compare"]["weekly"][0]["periods"]) == plan.WEEKS
    assert {w["metric"] for w in p["watches"]} >= {"average_order", "partner_share", "jobs_per_route_day"}
    assert p["alert_recipients"][-1] == "hello@lavelondon.com"
    # Before January 2027 there's no plan month to count against: no colour, not red.
    members = next(row for row in p["compare"]["monthly"] if row["key"] == "members")
    assert members["periods"][-1]["plan"] is None and members["periods"][-1]["rag"] == ""


def test_new_version_goes_live_and_profitability_follows(api, staff_headers):
    api.get("/api/staff/plan", headers=staff_headers)
    r = api.post("/api/staff/plan/versions", headers=staff_headers,
                 json={"drivers": {"margin_pct": 50, "route_day_pence": 17000}, "note": "Orange rates"})
    p = r.json()
    assert p["live"]["number"] == 2 and p["live"]["drivers"]["margin_pct"] == 50
    assert [v["number"] for v in p["versions"]] == [2, 1]
    a = api.get("/api/staff/profit", headers=staff_headers).json()["assumptions"]
    assert a["margin_pct"] == 50 and a["route_day_pence"] == 17000 and a["fixed_month_pence"] == 135000
    # Changing a cost figure in Profitability makes another version.
    api.put("/api/staff/profit/assumptions", headers=staff_headers, json={"fixed_month_pence": 150000})
    p = api.get("/api/staff/plan", headers=staff_headers).json()
    assert p["live"]["number"] == 3 and p["live"]["drivers"]["overheads_pence"] == 120000
    # An older version can be made live again.
    v1 = next(v for v in p["versions"] if v["number"] == 1)
    p = api.post(f"/api/staff/plan/versions/{v1['id']}/live", headers=staff_headers).json()
    assert p["live"]["number"] == 1 and api.get("/api/staff/profit", headers=staff_headers).json()["assumptions"]["margin_pct"] == 55
    assert api.post("/api/staff/plan/versions", headers=staff_headers, json={"drivers": {"margin_pct": "lots"}}).status_code == 400


def test_bands_colour_the_numbers():
    b = plan.BANDS
    assert plan.rag("average_order", 5200, 5000, b) == "green"
    assert plan.rag("average_order", 4700, 5000, b) == "amber"
    assert plan.rag("average_order", 4000, 5000, b) == "red"
    assert plan.rag("partner_share", 46, 45, b) == "amber" and plan.rag("partner_share", 50, 45, b) == "red"
    assert plan.rag("orders", 55, 60, b) == "amber" and plan.rag("orders", 50, 60, b) == "red"
    assert plan.rag("operating_profit", 100, 7500, b) == "amber" and plan.rag("operating_profit", -1, 7500, b) == "red"
    assert plan.rag("average_order", None, 5000, b) == ""


def test_watch_emails_when_crossed_and_when_it_recovers(api, db_session, staff_headers, monkeypatch):
    api.get("/api/staff/plan", headers=staff_headers)
    with db_session() as s:
        for w in s.query(PlanWatch).all():
            w.active = w.metric == "average_order"
        s.commit()
        values = iter([4200, 4300, 5100])
        monkeypatch.setattr(plan, "watch_value", lambda db, w, today: next(values))
        sent = plan.check_watches(s, date(2026, 10, 5))
        assert sent and "under £50.00" in sent[0]
        assert {m["to"] for m in mailer.OUTBOX} == set(plan.alert_recipients(s)) and "hello@lavelondon.com" in {m["to"] for m in mailer.OUTBOX}
        mailer.OUTBOX.clear()
        assert plan.check_watches(s, date(2026, 10, 5)) == []   # once a day
        assert plan.check_watches(s, date(2026, 10, 6)) == []   # still under: no email every day
        assert "back within" in plan.check_watches(s, date(2026, 10, 7))[0]
        w = s.query(PlanWatch).filter_by(metric="average_order").one()
        assert not w.crossed and len(w.readings) == 3


def test_watches_can_be_added_changed_and_removed(api, staff_headers):
    p = api.post("/api/staff/plan/watches", headers=staff_headers,
                 json={"metric": "allowance_use", "op": ">", "threshold": 90, "window": "month"}).json()
    w = next(x for x in p["watches"] if x["metric"] == "allowance_use")
    p = api.put(f"/api/staff/plan/watches/{w['id']}", headers=staff_headers, json={"threshold": 95, "active": False}).json()
    w = next(x for x in p["watches"] if x["id"] == w["id"])
    assert w["threshold"] == 95 and not w["active"]
    p = api.delete(f"/api/staff/plan/watches/{w['id']}", headers=staff_headers).json()
    assert all(x["id"] != w["id"] for x in p["watches"])
    assert api.post("/api/staff/plan/watches", headers=staff_headers, json={"metric": "nope", "op": "<", "threshold": 1}).status_code == 400
    p = api.put("/api/staff/plan/alert-to", headers=staff_headers, json={"alert_to": "hello@lavelondon.com; ops@lavelondon.com"}).json()
    assert p["alert_to"] == "hello@lavelondon.com, ops@lavelondon.com"


def test_launch_gate_uses_members_signed(api, db_session, staff_headers):
    with db_session() as s:
        for n, tier in enumerate(["essence"] * 3 + ["eclat"] * 2):
            c = Client(email=f"m{n}@example.com", first_name="M", email_verified_at=NOW)
            s.add(c)
            s.commit()
            s.add(Membership(client_id=c.id, plan=MembershipPlan(tier), status=MembershipStatus.active, created_at=datetime(2026, 9, 1)))
        s.commit()
    g = api.get("/api/staff/plan", headers=staff_headers).json()["gate"]
    assert g["members_signed"]["total"] == 5 and g["members_planned"]["total"] == 40
    plan_gates = {x["key"]: x for x in g["plan"]}
    assert plan_gates["margin"]["met"] and plan_gates["route"]["met"] and plan_gates["setup"]["met"]
    assert not plan_gates["ops"]["met"] and not g["ready"] and g["founding"]["cap"] == 50 and g["presale_target"] == 48
    g = api.put("/api/staff/plan/gate", headers=staff_headers, json={"key": "tailor", "done": True}).json()["gate"]
    tailor = next(i for i in g["items"] if i["key"] == "tailor")
    assert tailor["done"] and tailor["by"] == "Ada"
    assert next(x for x in g["signed"] if x["key"] == "ops")["value"] == 1


def test_only_admins_see_the_plan(api):
    r = api.post("/api/staff/auth/login", json={"email": "driver@lavelondon.com", "password": "driver-password"})
    api.cookies.clear()
    assert api.get("/api/staff/plan", headers={"Authorization": f"Bearer {r.json()['token']}"}).status_code == 403


def test_profit_weeks_unchanged_by_the_period_refactor(api, staff_headers):
    weeks = api.get("/api/staff/profit", headers=staff_headers).json()["weeks"]
    assert len(weeks) == profit.WEEKS and set(weeks[0]) >= {"week", "route_days", "jobs_per_route_day", "after_fixed_pence", "current"}


def test_try_a_change_saves_nothing(api, staff_headers):
    base = api.get("/api/staff/plan", headers=staff_headers).json()
    assert base["sensitivity"]["month_one_profit_pence"] == plan.monthly(plan.DEFAULTS)[0]["operating_profit_pence"]
    r = api.post("/api/staff/plan/try", headers=staff_headers, json={"changes": {"min_route_days": 9}}).json()
    assert r["base"]["gate_route_met"] and not r["tried"]["gate_route_met"]
    assert r["base"]["month_one_profit_pence"] - r["tried"]["month_one_profit_pence"] == 2 * 16500
    assert r["drivers"] == {"min_route_days": 9.0}
    # Pre-sale at 120% of plan: 48 founding members.
    r = api.post("/api/staff/plan/try", headers=staff_headers, json={"changes": {"presale_pct": 120}}).json()
    assert r["tried"]["members_month_one"] == 48 and r["drivers"]["founding_essence"] == 30
    assert api.get("/api/staff/plan", headers=staff_headers).json()["live"]["number"] == 1


def test_cash_view_and_runway(api, staff_headers):
    c = api.get("/api/staff/plan", headers=staff_headers).json()["cash"]
    assert c["runway"] is None and c["last_30"]["fixed_pence"] == -135000
    c = api.put("/api/staff/plan/bank", headers=staff_headers, json={"pence": 500000, "on": "2026-10-01"}).json()["cash"]
    r = c["runway"]
    assert r["balance_pence"] == 500000 and r["fixed_weeks_covered"] == round(500000 / (135000 * 12 / 52), 1)
    assert r["weeks"] is not None and not r["cash_positive"]
    assert api.put("/api/staff/plan/bank", headers=staff_headers, json={"pence": "lots"}).status_code == 400


def test_old_saved_bands_carry_over_after_a_rename(api, db_session, staff_headers):
    """Plan v1 was saved with "booked_share"; it became "allowance_use" (13 Dec). The page must still open."""
    from app.models import PlanVersion
    api.get("/api/staff/plan", headers=staff_headers)
    with db_session() as s:
        v = s.query(PlanVersion).filter_by(live=True).one()
        v.bands = {**v.bands, "booked_share": {"better": "lower", "green": 70, "amber": 90}}
        v.bands.pop("allowance_use", None)
        s.commit()
    r = api.get("/api/staff/plan", headers=staff_headers)
    assert r.status_code == 200
    bands = r.json()["live"]["bands"]
    assert "booked_share" not in bands and bands["allowance_use"]["green"] == 70
