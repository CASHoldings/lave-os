"""Plan vs actual (Admin → Plan vs actual).

The plan is the LAVE Day-One Planning Model (built from DOM-001), saved here as numbered versions. Admin is the single
source of the plan once a version is saved; the Google Sheet is for trying scenarios (Stanley, 11 December 2026).
`monthly()` works the plan's twelve months out with the same formulas as the sheet's "Monthly plan" tab, so Plan v1
gives the sheet's figures (month one: £405 operating profit).

Each key number is compared with what LAVE OS records, week by week and month by month, and flagged green, amber or
red by the live version's bands. A watchlist checks chosen numbers daily and emails when one crosses its threshold
and when it recovers. The launch gate measures DOM-001's four gates against members actually signed.
"""
import json
import math
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (Booking, BookingKind, BookingMode, BookingStatus, Membership, MembershipPlan, MembershipStatus,
                        Partner, PartnerItem, PlanVersion, PlanWatch, SiteSetting, WindowType)
from app.services import allowance
from app.services.clock import local_now

TIERS = ("essence", "elevate", "eclat")

# key, label, unit, value in Plan v1 (the planning model's Inputs tab), group. Units: "pence", "pct", "num", "month".
DRIVERS = [
    ("start_month", "Plan start month", "month", "2027-01", "Start"),
    ("price_essence", "Essence price a month", "pence", 2900, "Membership"),
    ("price_elevate", "Elevate price a month", "pence", 5900, "Membership"),
    ("price_eclat", "Éclat price a month", "pence", 12900, "Membership"),
    ("annual_months", "Annual prepay: months charged", "num", 10, "Membership"),
    ("allow_essence", "Essence allowance cost to LAVE at full use", "pence", 1000, "Membership"),
    ("allow_elevate", "Elevate allowance cost to LAVE at full use", "pence", 3200, "Membership"),
    ("allow_eclat", "Éclat allowance cost to LAVE at full use", "pence", 7500, "Membership"),
    ("allowance_use_pct", "Allowance use", "pct", 100, "Membership"),
    ("founding_essence", "Founding members: Essence", "num", 25, "Members"),
    ("founding_elevate", "Founding members: Elevate", "num", 10, "Members"),
    ("founding_eclat", "Founding members: Éclat", "num", 5, "Members"),
    ("new_essence", "New Essence members a month", "num", 5, "Members"),
    ("new_elevate", "New Elevate members a month", "num", 2, "Members"),
    ("new_eclat", "New Éclat members a month", "num", 1, "Members"),
    ("churn_pct", "Members leaving each month", "pct", 3, "Members"),
    ("orders_per_member", "Dry-cleaning orders per member a month", "num", 1.5, "Orders"),
    ("nonmember_orders", "Non-member orders a month", "num", 0, "Orders"),
    ("order_value_pence", "Average order value", "pence", 5000, "Orders"),
    ("margin_pct", "Margin after processor", "pct", 55, "Orders"),
    ("packaging_pence", "Packaging per order", "pence", 75, "Orders"),
    ("card_fee_pct", "Card fee", "pct", 1.5, "Orders"),
    ("card_fee_fixed_pence", "Card fee per payment", "pence", 20, "Orders"),
    ("biz_launch", "Business accounts at launch", "num", 2, "Business"),
    ("biz_added", "Business accounts added a month", "num", 0.25, "Business"),
    ("biz_contribution_pence", "Contribution per business account a month", "pence", 20000, "Business"),
    ("biz_stops", "Stops per business account a month", "num", 4.33, "Business"),
    ("repairs_per_member", "Paid repairs per member a month", "num", 0.375, "Extras"),
    ("repair_price_pence", "Repair price", "pence", 2500, "Extras"),
    ("tailor_share_pct", "Tailor's share of repair price", "pct", 50, "Extras"),
    ("boxes_per_member", "Extra storage boxes per member", "num", 0.125, "Extras"),
    ("box_price_pence", "Storage box price a month", "pence", 1500, "Extras"),
    ("stops_per_hour", "Stops an hour", "num", 8, "Routes"),
    ("route_hours", "Hours in a route day", "num", 6.5, "Routes"),
    ("min_route_days", "Minimum route days a month", "num", 7, "Routes"),  # 9 → 7, Stanley 11 Dec 2026 (sheet Reasons 14)
    ("route_day_pence", "Route day: driver and van hire", "pence", 16500, "Routes"),
    ("essence_collections", "Essence collections a month", "num", 2.17, "Routes"),
    ("weekly_collections", "Weekly collections a month", "num", 4.33, "Routes"),
    ("extra_collections", "Extra collections a month, Elevate and Éclat", "num", 1, "Routes"),
    ("one_hour_share_pct", "Share of Elevate and Éclat legs booked as one-hour windows", "pct", 25, "Routes"),
    ("one_hour_leg_pence", "Cost of a one-hour leg", "pence", 695, "Routes"),
    ("min_jobs_per_day", "Fewest paid jobs to run a route day", "num", 8, "Routes"),
    ("target_jobs_per_day", "Target jobs per route day", "num", 12, "Routes"),
    ("overheads_pence", "Lean overheads a month", "pence", 105000, "Fixed costs"),
    ("storage_unit_pence", "Storage unit a month", "pence", 30000, "Fixed costs"),
    ("founder_salary_pence", "Founder salary a month", "pence", 0, "Fixed costs"),
    ("experiences_pence", "Member experiences budget a month", "pence", 0, "Fixed costs"),
    ("kit_pence", "Welcome kit per new member", "pence", 1100, "Launch"),
    ("acq_new_pence", "Acquisition spend per new member", "pence", 3500, "Launch"),
    ("acq_founding_pence", "Acquisition spend per founding member", "pence", 0, "Launch"),
    ("prepay_share_pct", "Share prepaying annually", "pct", 0, "Launch"),
    ("presale_target", "Founding pre-sale target (members)", "num", 48, "Launch"),  # Stanley 11 Dec 2026 (sheet Reasons 15)
    ("setup_pence", "Setup costs", "pence", 100000, "Launch"),
    ("cash_at_launch_pence", "Cash at launch", "pence", 0, "Launch"),
    ("target_order_pence", "Target average order", "pence", 5000, "Targets"),
    ("target_contribution_pence", "Target contribution per order", "pence", 2600, "Targets"),
]
DEFAULTS = {k: v for k, _, _, v, _ in DRIVERS}
UNITS = {k: u for k, _, u, _, _ in DRIVERS}

# Green / amber limits. "higher": green at or above `green`, amber at or above `amber`, red below; "lower": the reverse.
BANDS = {
    "average_order": {"better": "higher", "green": 5000, "amber": 4500},
    "contribution_per_order": {"better": "higher", "green": 2600, "amber": 2300},
    "partner_share": {"better": "lower", "green": 45, "amber": 48},
    "jobs_per_route_day": {"better": "higher", "green": 12, "amber": 8},
    "allowance_use": {"better": "lower", "green": 80, "amber": 95},
    "one_hour_share": {"better": "lower", "green": 25, "amber": 35},
    "left_rate": {"better": "lower", "green": 3, "amber": 4},
    "count_tolerance_pct": 10,   # members, new members and orders: amber within this much below plan
}

# The numbers compared with the plan. kind: "count" compares with the plan's month; "band" with the bands above;
# "profit" green at or above plan, amber above £0, red at or below £0.
METRICS = [
    ("members", "Active members", "num", "count"),
    ("new_members", "New members", "num", "count"),
    ("left_rate", "Members leaving", "pct", "band"),
    ("orders", "Orders", "num", "count"),
    ("average_order", "Average order", "pence", "band"),
    ("contribution_per_order", "Contribution per order", "pence", "band"),
    ("partner_share", "Partner cost share", "pct", "band"),
    ("jobs_per_route_day", "Paid jobs per route day", "num", "band"),
    ("allowance_use", "Allowance use (items covered of those included)", "pct", "band"),
    ("one_hour_share", "One-hour share, Elevate and Éclat", "pct", "band"),
    ("operating_profit", "Operating profit (estimate)", "pence", "profit"),
]
METRIC_LABELS = {k: label for k, label, _, _ in METRICS}
METRIC_UNITS = {k: unit for k, _, unit, _ in METRICS}
FLOWS = {"new_members", "orders", "operating_profit"}  # a week's plan is the month's × 12 / 52

WINDOWS = {"2w": "last 2 weeks", "4w": "last 4 weeks", "month": "last month"}
DEFAULT_WATCHES = [
    ("average_order", "<", 5000, "4w"),
    ("contribution_per_order", "<", 2600, "4w"),
    ("partner_share", ">", 45, "4w"),
    ("jobs_per_route_day", "<", 8, "2w"),
    ("one_hour_share", ">", 25, "4w"),
    ("left_rate", ">", 3, "month"),
    ("operating_profit", "<", 0, "month"),
]

GATE_ITEMS = [
    ("sofresh", "SoFresh terms accepted and 3 test bags passed"),
    ("tailor", "Tailor engaged"),
    ("insurance", "Transit, bailee's and stored-goods insurance bound"),
    ("storage", "Storage unit secured"),
]
GATE_KEY = "plan.gate"
ALERT_TO_KEY = "plan.alert_to"
ALERT_TO_DEFAULT = "hello@lavelondon.com"
SEEDED_KEY = "plan.watches_seeded"
WEEKS, MONTHS = 8, 6


class PlanError(ValueError):
    pass


def _round(x: float) -> int:
    """Google Sheets' ROUND: halves away from zero."""
    return int(math.floor(abs(x) + 0.5)) * (1 if x >= 0 else -1)


# Versions ---------------------------------------------------------------------------------------------------------


def live(db: Session) -> PlanVersion | None:
    return db.scalar(select(PlanVersion).where(PlanVersion.live.is_(True)))


def live_drivers(db: Session) -> dict:
    v = live(db)
    return {**DEFAULTS, **(v.drivers if v else {})}


RENAMED_BANDS = {"booked_share": "allowance_use"}  # 13 Dec 2026: "Members who booked" became real allowance use


def _known_bands(saved: dict | None) -> dict:
    """A saved version's bands, with renamed numbers carried over and retired ones dropped."""
    out = {}
    for k, v in (saved or {}).items():
        k = RENAMED_BANDS.get(k, k)
        if k in BANDS:
            out[k] = v
    return out


def live_bands(db: Session) -> dict:
    v = live(db)
    return {**BANDS, **_known_bands(v.bands if v else None)}


def ensure_v1(db: Session) -> PlanVersion:
    """Plan v1, from the planning model, the first time the plan is used."""
    v = live(db)
    if v:
        return v
    v = PlanVersion(number=1, name="Plan v1 (DOM-001 planning model)", drivers=dict(DEFAULTS), bands=json.loads(json.dumps(BANDS)),
                    note="From the LAVE Day-One Planning Model's Inputs tab, 11 December 2026.", live=True, created_by="LAVE OS")
    db.add(v)
    db.commit()
    return v


def _clean_drivers(drivers: dict) -> dict:
    out = {}
    for k, v in (drivers or {}).items():
        if k not in DEFAULTS or v is None or v == "":
            continue
        if UNITS[k] == "month":
            try:
                datetime.strptime(str(v), "%Y-%m")
            except ValueError as e:
                raise PlanError("Give the start month as YYYY-MM, for example 2027-01.") from e
            out[k] = str(v)
            continue
        try:
            n = float(v)
        except (TypeError, ValueError) as e:
            raise PlanError(f"Check “{dict((d[0], d[1]) for d in DRIVERS)[k]}”: it needs a number.") from e
        if n < 0:
            raise PlanError("Plan figures can't be negative.")
        out[k] = int(round(n)) if UNITS[k] == "pence" else n
    return out


def _clean_bands(bands: dict) -> dict:
    out = {}
    for k, v in (bands or {}).items():
        if k == "count_tolerance_pct":
            out[k] = float(v)
        elif k in BANDS and isinstance(v, dict):
            out[k] = {"better": BANDS[k]["better"], "green": float(v.get("green", BANDS[k]["green"])),
                      "amber": float(v.get("amber", BANDS[k]["amber"]))}
    return out


def save_version(db: Session, drivers: dict | None = None, bands: dict | None = None, name: str = "", note: str = "",
                 by: str = "") -> PlanVersion:
    """A new version from the live one with `drivers` and `bands` changed; it becomes the live version."""
    current = ensure_v1(db)
    new_drivers = {**DEFAULTS, **current.drivers, **_clean_drivers(drivers or {})}
    new_bands = {**BANDS, **_known_bands(current.bands), **_clean_bands(bands or {})}
    number = (db.scalar(select(func.max(PlanVersion.number))) or 0) + 1
    current.live = False
    v = PlanVersion(number=number, name=(name or f"Plan v{number}").strip()[:120], drivers=new_drivers, bands=new_bands,
                    note=(note or "").strip()[:2000], live=True, created_by=by[:120])
    db.add(v)
    db.commit()
    return v


def make_live(db: Session, version_id: int) -> PlanVersion:
    v = db.get(PlanVersion, version_id)
    if not v:
        raise PlanError("That plan version doesn't exist.")
    for other in db.scalars(select(PlanVersion).where(PlanVersion.live.is_(True))):
        other.live = False
    v.live = True
    db.commit()
    return v


def describe(v: PlanVersion) -> dict:
    return {"id": v.id, "number": v.number, "name": v.name, "note": v.note, "live": v.live, "created_by": v.created_by,
            "created_at": v.created_at.isoformat() if v.created_at else None}


# The plan's months: the sheet's "Monthly plan" tab --------------------------------------------------------------


def monthly(d: dict, months: int = 12) -> list[dict]:
    """Twelve months of the plan, in pence, with the same formulas as the planning model."""
    d = {**DEFAULTS, **d}
    pct = lambda k: d[k] / 100  # noqa: E731
    price = {t: d[f"price_{t}"] for t in TIERS}
    allow = {t: d[f"allow_{t}"] for t in TIERS}
    founding = {t: d[f"founding_{t}"] for t in TIERS}
    founding_fees = sum(founding[t] * price[t] for t in TIERS)
    start = datetime.strptime(d["start_month"], "%Y-%m").date()
    out, counts, cash, cumulative = [], dict(founding), d["cash_at_launch_pence"], 0.0
    for m in range(1, months + 1):
        if m > 1:
            counts = {t: _round(counts[t] * (1 - pct("churn_pct")) + d[f"new_{t}"]) for t in TIERS}
        total = sum(counts.values())
        new = sum(founding.values()) if m == 1 else sum(d[f"new_{t}"] for t in TIERS)
        biz = d["biz_launch"] + math.floor(d["biz_added"] * (m - 1))
        fees = sum(counts[t] * price[t] for t in TIERS)
        prepay_discount = -pct("prepay_share_pct") * founding_fees * (12 - d["annual_months"]) / 12
        allowance = -sum(counts[t] * allow[t] for t in TIERS) * pct("allowance_use_pct")
        membership_margin = fees + prepay_discount + allowance
        orders = total * d["orders_per_member"] + d["nonmember_orders"]
        sales = orders * d["order_value_pence"]
        cleaning_contribution = sales * pct("margin_pct")
        packaging = -orders * d["packaging_pence"]
        card_orders = -(sales * pct("card_fee_pct") + orders * d["card_fee_fixed_pence"])
        card_membership = -((fees + prepay_discount) * pct("card_fee_pct") + total * d["card_fee_fixed_pence"])
        business = biz * d["biz_contribution_pence"]
        repairs = total * d["repairs_per_member"] * d["repair_price_pence"] * (1 - pct("tailor_share_pct"))
        storage = total * d["boxes_per_member"] * d["box_price_pence"]
        contribution = (membership_margin + cleaning_contribution + packaging + card_orders + card_membership + business
                        + repairs + storage)
        weekly_legs = (counts["elevate"] + counts["eclat"]) * (d["weekly_collections"] + d["extra_collections"])
        stops = counts["essence"] * d["essence_collections"] + weekly_legs + biz * d["biz_stops"]
        per_day = d["stops_per_hour"] * d["route_hours"]
        route_days = max(d["min_route_days"], math.ceil(stops / per_day) if per_day else 0)
        route_cost = -route_days * d["route_day_pence"]
        one_hour = -weekly_legs * 2 * pct("one_hour_share_pct") * d["one_hour_leg_pence"]
        fixed = d["overheads_pence"] + d["storage_unit_pence"] + d["founder_salary_pence"] + d["experiences_pence"]
        operating = contribution + route_cost + one_hour - fixed
        kits = -new * d["kit_pence"]
        acquisition = -new * (d["acq_founding_pence"] if m == 1 else d["acq_new_pence"])
        after_acquisition = operating + kits + acquisition
        cumulative += after_acquisition
        prepay_in = pct("prepay_share_pct") * founding_fees * d["annual_months"] if m == 1 else 0
        prepaid_counted = -pct("prepay_share_pct") * founding_fees * d["annual_months"] / 12
        setup = -d["setup_pence"] if m == 1 else 0
        opening = cash
        cash = opening + after_acquisition + prepay_in + prepaid_counted + setup
        month = date(start.year + (start.month - 1 + m - 1) // 12, (start.month - 1 + m - 1) % 12 + 1, 1)
        r = lambda x: int(round(x))  # noqa: E731
        out.append({
            "month": m, "start": month.isoformat(), "label": month.strftime("%b %Y"),
            "members": {**counts, "total": total}, "new_members": new, "business_accounts": biz,
            "membership_fees_pence": r(fees), "membership_margin_pence": r(membership_margin),
            "orders": round(orders, 1), "sales_pence": r(sales), "contribution_pence": r(contribution),
            "stops": round(stops, 1), "route_days": route_days, "route_cost_pence": r(route_cost),
            "one_hour_cost_pence": r(one_hour), "fixed_pence": r(fixed), "operating_profit_pence": r(operating),
            "after_acquisition_pence": r(after_acquisition), "cumulative_pence": r(cumulative),
            "closing_cash_pence": r(cash), "committed_margin_pence": r(membership_margin + card_membership + business),
            "orders_per_route_day": round(orders / route_days, 1) if route_days else None,
            "left_members": (_round(sum(out[-1]["members"][t] for t in TIERS) * pct("churn_pct")) if out else 0),
            "kits_pence": r(-kits), "setup_pence": r(-setup),
        })
    return out


# Actuals ----------------------------------------------------------------------------------------------------------


def _dt(d: date) -> datetime:
    return datetime.combine(d, time.min)


def _members_at(db: Session, when: date) -> dict:
    """Paying members on a day, by tier: active or past due then, including those who left later."""
    at = _dt(when)
    counts = {t: 0 for t in TIERS}
    rows = db.scalars(select(Membership).where(Membership.created_at < at,
                                               Membership.status != MembershipStatus.pending)).all()
    for m in rows:
        left = m.status == MembershipStatus.cancelled and m.updated_at and m.updated_at < at
        if not left:
            counts[m.plan.value] = counts.get(m.plan.value, 0) + 1
    return counts


def _members_now(db: Session) -> dict:
    counts = {t: 0 for t in TIERS}
    for m in db.scalars(select(Membership).where(Membership.status.in_([MembershipStatus.active, MembershipStatus.past_due]))):
        counts[m.plan.value] = counts.get(m.plan.value, 0) + 1
    return counts


def actual(db: Session, first: date, end: date) -> dict:
    """What LAVE OS recorded from `first` up to (not including) `end`."""
    from app.services import partner_statements, profit
    a = profit.assumptions(db)
    d = live_drivers(db)
    f = profit.period(db, a, first, end)
    start_counts, end_counts = _members_at(db, first), _members_at(db, min(end, local_now().date() + timedelta(days=1)))
    members = sum(end_counts.values())
    new = db.scalar(select(func.count()).select_from(Membership).where(
        Membership.created_at >= _dt(first), Membership.created_at < _dt(end), Membership.status != MembershipStatus.pending)) or 0
    left = db.scalar(select(func.count()).select_from(Membership).where(
        Membership.status == MembershipStatus.cancelled, Membership.updated_at >= _dt(first), Membership.updated_at < _dt(end))) or 0
    at_start = sum(start_counts.values())

    items = db.scalars(select(PartnerItem).where(PartnerItem.back_at >= _dt(first), PartnerItem.back_at < _dt(end),
                                                 PartnerItem.status.in_(partner_statements.BILLABLE))).all()
    revenue, cost = sum(i.revenue_pence or 0 for i in items), sum(i.cost_pence or 0 for i in items)

    weekly_clients = select(Membership.client_id).where(Membership.plan.in_([MembershipPlan.elevate, MembershipPlan.eclat]))
    legs = db.scalars(select(Booking).where(Booking.mode == BookingMode.lave_collects, Booking.status != BookingStatus.cancelled,
                                            Booking.starts_at >= _dt(first), Booking.starts_at < _dt(end),
                                            Booking.client_id.in_(weekly_clients))).all()
    hour_legs = sum(1 for b in legs if b.window_type == WindowType.hour)

    # Allowance use: items covered at check-in (app/services/allowance.py) against what active members were entitled to.
    use = allowance.month_use(db, _dt(first), _dt(end))
    share = months = (end - first).days / (365 / 12)
    entitled = use["entitled"] * months
    use_pct = round(100 * use["used"] / entitled) if entitled else None

    # Operating profit, estimated: order contribution, membership fees less the allowance (at the plan's cost per tier,
    # scaled by the real use where items were covered, the plan's use where nothing was recorded yet),
    # less card fees on membership, route days, one-hour legs and fixed costs for the period. Business accounts
    # aren't recorded in LAVE OS yet, so they're left out.
    fees = sum(end_counts[t] * d[f"price_{t}"] for t in TIERS) * share
    def tier_use(t):
        v = use["by_tier"].get(t, {})
        return v["used"] / (v["entitled"] * months) if v.get("entitled") and months and use["used"] else d["allowance_use_pct"] / 100
    allowance_cost = sum(end_counts[t] * d[f"allow_{t}"] * min(tier_use(t), 1) for t in TIERS) * share
    card = (fees * d["card_fee_pct"] / 100 + members * d["card_fee_fixed_pence"] * share)
    fixed = (d["overheads_pence"] + d["storage_unit_pence"] + d["founder_salary_pence"] + d["experiences_pence"]) * share
    operating = f["contribution_pence"] + fees - allowance_cost - card - f["route_cost_pence"] - hour_legs * d["one_hour_leg_pence"] - fixed
    has_activity = bool(f["orders"] or f["route_days"] or members)
    return {
        "members": members, "members_by_tier": end_counts, "new_members": new,
        "left_rate": round(100 * left / at_start, 1) if at_start else None,
        "orders": f["orders"], "average_order": f["average_order_pence"], "contribution_per_order": f["contribution_per_order_pence"],
        "partner_share": round(100 * cost / revenue, 1) if revenue else None,
        "jobs_per_route_day": f["jobs_per_route_day"],
        "allowance_use": use_pct, "allowance_items": use["used"],
        "one_hour_share": round(100 * hour_legs / len(legs)) if legs else None,
        "operating_profit": round(operating) if has_activity else None,
        "route_days": f["route_days"], "partner_items": len(items), "weekly_member_legs": len(legs),
    }


# Comparing -------------------------------------------------------------------------------------------------------


def _month_index(d: dict, day: date) -> int | None:
    start = datetime.strptime(d["start_month"], "%Y-%m").date()
    i = (day.year - start.year) * 12 + day.month - start.month + 1
    return i if 1 <= i <= 12 else None


def plan_value(d: dict, months: list[dict], metric: str, day: date, weekly: bool) -> float | None:
    """The plan's figure for a period starting on `day`."""
    i = _month_index(d, day)
    if metric == "average_order":
        return d["target_order_pence"]
    if metric == "contribution_per_order":
        return d["target_contribution_pence"]
    if metric == "partner_share":
        return 100 - d["margin_pct"]
    if metric == "jobs_per_route_day":
        return d["min_jobs_per_day"]
    if metric == "allowance_use":
        return d["allowance_use_pct"]
    if metric == "one_hour_share":
        return d["one_hour_share_pct"]
    if metric == "left_rate":
        return d["churn_pct"]
    if i is None:
        return None
    m = months[i - 1]
    value = {"members": m["members"]["total"], "new_members": m["new_members"], "orders": m["orders"],
             "operating_profit": m["operating_profit_pence"]}[metric]
    if weekly and metric in FLOWS:
        value = value * 12 / 52
    return round(value, 1) if metric != "operating_profit" else round(value)


def rag(metric: str, value, plan, bands: dict) -> str:
    """"green", "amber", "red", or "" when there's nothing to judge."""
    if value is None:
        return ""
    kind = dict((k, kd) for k, _, _, kd in METRICS)[metric]
    if kind == "band":
        b = bands.get(metric) or BANDS[metric]
        if b["better"] == "higher":
            return "green" if value >= b["green"] else "amber" if value >= b["amber"] else "red"
        return "green" if value <= b["green"] else "amber" if value <= b["amber"] else "red"
    if plan is None:
        return ""
    if kind == "profit":
        return "green" if value >= plan else "amber" if value > 0 else "red"
    tolerance = bands.get("count_tolerance_pct", BANDS["count_tolerance_pct"]) / 100
    return "green" if value >= plan else "amber" if value >= plan * (1 - tolerance) else "red"


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _month_start(d: date) -> date:
    return d.replace(day=1)


def _next_month(d: date) -> date:
    return date(d.year + d.month // 12, d.month % 12 + 1, 1)


def compare(db: Session, today: date | None = None) -> dict:
    today = today or local_now().date()
    d, bands = live_drivers(db), live_bands(db)
    months = monthly(d)
    weeks = [_week_start(today) - timedelta(weeks=n) for n in range(WEEKS - 1, -1, -1)]
    month_starts = [_month_start(today)]
    while len(month_starts) < MONTHS:
        month_starts.insert(0, _month_start(month_starts[0] - timedelta(days=1)))

    def series(periods, weekly):
        rows = {k: [] for k, _, _, _ in METRICS}
        for first, end, label, current in periods:
            got = actual(db, first, end)
            for k, _, _, _ in METRICS:
                p = plan_value(d, months, k, first, weekly)
                rows[k].append({"start": first.isoformat(), "label": label, "current": current, "plan": p,
                                "actual": got[k], "rag": rag(k, got[k], p, bands)})
        return [{"key": k, "label": label, "unit": unit, "periods": rows[k]} for k, label, unit, _ in METRICS]

    week_periods = [(w, w + timedelta(days=7), w.strftime("%d %b"), w == _week_start(today)) for w in weeks]
    month_periods = [(m, _next_month(m), m.strftime("%b %Y"), m == _month_start(today)) for m in month_starts]
    return {"weekly": series(week_periods, True), "monthly": series(month_periods, False),
            "plan_starts": months[0]["start"], "started": today >= date.fromisoformat(months[0]["start"])}


# Watchlist -------------------------------------------------------------------------------------------------------


def seed_watches(db: Session) -> None:
    if db.get(SiteSetting, SEEDED_KEY):
        return
    for metric, op, threshold, window in DEFAULT_WATCHES:
        db.add(PlanWatch(metric=metric, op=op, threshold=threshold, window=window))
    db.add(SiteSetting(key=SEEDED_KEY, value="1"))
    db.commit()


def _window(window: str, today: date) -> tuple[date, date]:
    if window == "2w":
        return today - timedelta(days=14), today
    if window == "month":
        end = _month_start(today)
        return _month_start(end - timedelta(days=1)), end
    return today - timedelta(days=28), today


def watch_value(db: Session, w: PlanWatch, today: date) -> float | None:
    first, end = _window(w.window, today)
    return actual(db, first, end).get(w.metric)


def save_watch(db: Session, data: dict, watch: PlanWatch | None = None) -> PlanWatch:
    metric, op, window = data.get("metric"), data.get("op"), data.get("window", "4w")
    if metric not in METRIC_LABELS:
        raise PlanError("Choose a number to watch.")
    if op not in ("<", ">"):
        raise PlanError("Choose “under” or “over”.")
    if window not in WINDOWS:
        raise PlanError("Choose how far back to check.")
    try:
        threshold = float(data.get("threshold"))
    except (TypeError, ValueError) as e:
        raise PlanError("Give the threshold as a number.") from e
    w = watch or PlanWatch()
    changed = (w.metric, w.op, w.threshold, w.window) != (metric, op, threshold, window)
    w.metric, w.op, w.threshold, w.window = metric, op, threshold, window
    w.active = bool(data.get("active", True))
    if changed:
        w.crossed, w.changed_at, w.readings = False, None, []
    db.add(w)
    db.commit()
    return w


def fmt(metric: str, value) -> str:
    if value is None:
        return "–"
    unit = METRIC_UNITS.get(metric)
    if unit == "pence":
        return ("−" if value < 0 else "") + f"£{abs(value) / 100:,.2f}"
    if unit == "pct":
        return f"{value:g}%"
    return f"{value:g}"


def describe_watch(w: PlanWatch) -> dict:
    return {"id": w.id, "metric": w.metric, "label": METRIC_LABELS.get(w.metric, w.metric), "unit": METRIC_UNITS.get(w.metric),
            "op": w.op, "threshold": w.threshold, "window": w.window, "window_label": WINDOWS.get(w.window, w.window),
            "active": w.active, "crossed": w.crossed, "last_value": w.last_value,
            "checked_on": w.checked_on.isoformat() if w.checked_on else None,
            "changed_at": w.changed_at.isoformat() if w.changed_at else None, "readings": w.readings or []}


def alert_recipients(db: Session) -> list[str]:
    from app.config import get_settings
    from app.services import shop
    s = get_settings()
    extra = shop.setting(db, ALERT_TO_KEY, ALERT_TO_DEFAULT)
    out = []
    for a in [s.alert_email or s.contact_address, *extra.replace(";", ",").split(",")]:
        a = (a or "").strip()
        if a and a.lower() not in [x.lower() for x in out]:
            out.append(a)
    return out


def check_watches(db: Session, today: date | None = None) -> list[str]:
    """Once a day: email when a watched number crosses its threshold, and again when it recovers."""
    from app.config import get_settings
    from app.services import mailer
    today = today or local_now().date()
    seed_watches(db)
    sent = []
    for w in db.scalars(select(PlanWatch).where(PlanWatch.active.is_(True))).all():
        if w.checked_on == today:
            continue
        value = watch_value(db, w, today)
        w.checked_on = today
        w.last_value = value
        if value is None:
            db.commit()
            continue
        w.readings = ([*(w.readings or []), [today.isoformat(), value]])[-4:]
        crossed = value < w.threshold if w.op == "<" else value > w.threshold
        if crossed != w.crossed:
            w.crossed, w.changed_at = crossed, local_now()
            label = METRIC_LABELS.get(w.metric, w.metric)
            word = "under" if w.op == "<" else "over"
            subject = (f"LAVE watchlist: {label} is {word} {fmt(w.metric, w.threshold)}" if crossed
                       else f"LAVE watchlist: {label} is back within {fmt(w.metric, w.threshold)}")
            history = "\n".join(f"  {d_}: {fmt(w.metric, v)}" for d_, v in w.readings)
            text = (f"{label}, {WINDOWS.get(w.window, w.window)}: {fmt(w.metric, value)}.\n"
                    f"Your threshold: {word} {fmt(w.metric, w.threshold)}.\n\nLast readings:\n{history}\n\n"
                    f"See it in Admin → Plan vs actual: {get_settings().site_url}/admin#/plan\n\n"
                    "You'll hear again when it recovers, not every day in between.")
            from app.services import digest
            if not digest.note("Watchlist", subject.removeprefix("LAVE watchlist: "),
                               f"{WINDOWS.get(w.window, w.window)}: {fmt(w.metric, value)}. See Admin → Numbers."):
                for to in alert_recipients(db):
                    mailer.send(to, subject, text)
            sent.append(subject)
        db.commit()
    return sent


# Launch gate -----------------------------------------------------------------------------------------------------


def gate_ticks(db: Session) -> dict:
    row = db.get(SiteSetting, GATE_KEY)
    return json.loads(row.value) if row and row.value else {}


def tick_gate(db: Session, key: str, done: bool, by: str) -> dict:
    if key not in dict(GATE_ITEMS):
        raise PlanError("That isn't one of the launch gate items.")
    ticks = gate_ticks(db)
    ticks[key] = {"done": bool(done), "by": by[:120], "at": local_now().isoformat(timespec="minutes")}
    row = db.get(SiteSetting, GATE_KEY) or SiteSetting(key=GATE_KEY)
    row.value = json.dumps(ticks)
    db.add(row)
    db.commit()
    return ticks


def gate(db: Session) -> dict:
    """DOM-001's four launch gates (s9): the plan's month one, and the same sums with the members actually signed."""
    from app.services import journey
    d = live_drivers(db)
    plan_month = monthly(d, 1)[0]
    signed = _members_now(db)
    as_signed = monthly({**d, **{f"founding_{t}": signed[t] for t in TIERS}}, 1)[0]
    ticks = gate_ticks(db)
    sofresh = db.scalar(select(Partner).where(func.lower(Partner.name).like("%sofresh%")))
    items = [{"key": k, "label": label, "done": bool(ticks.get(k, {}).get("done")), "by": ticks.get(k, {}).get("by"),
              "at": ticks.get(k, {}).get("at"),
              "hint": (f"SoFresh is {sofresh.status.value} in Admin → Partners." if k == "sofresh" and sofresh else "")}
             for k, label in GATE_ITEMS]
    done = sum(1 for i in items if i["done"])

    def gates(m: dict) -> list[dict]:
        setup_needs = m["kits_pence"] + m["setup_pence"]
        first_money = m["membership_fees_pence"]
        return [
            {"key": "margin", "label": "Committed margin covers fixed costs", "value": m["committed_margin_pence"],
             "needs": m["fixed_pence"], "unit": "pence", "met": m["committed_margin_pence"] >= m["fixed_pence"]},
            {"key": "route", "label": "Paid orders per route day", "value": m["orders_per_route_day"],
             "needs": d["min_jobs_per_day"], "unit": "num", "met": (m["orders_per_route_day"] or 0) >= d["min_jobs_per_day"]},
            {"key": "setup", "label": "Prepayments and first-month fees cover setup costs", "value": first_money,
             "needs": setup_needs, "unit": "pence", "met": first_money >= setup_needs},
            {"key": "ops", "label": "Operations ready", "value": done, "needs": len(items), "unit": "num", "met": done == len(items)},
        ]
    plan_gates, actual_gates = gates(plan_month), gates(as_signed)
    return {"plan": plan_gates, "signed": actual_gates, "items": items, "members_signed": {**signed, "total": sum(signed.values())},
            "members_planned": plan_month["members"], "met": sum(1 for g in actual_gates if g["met"]),
            "ready": all(g["met"] for g in actual_gates), "founding": journey.founding_places(db),
            "presale_target": int(d["presale_target"])}


# The page --------------------------------------------------------------------------------------------------------


def overview(db: Session) -> dict:
    from app.services import shop
    v = ensure_v1(db)
    seed_watches(db)
    d = live_drivers(db)
    return {
        "live": {**describe(v), "drivers": d, "bands": live_bands(db)},
        "versions": [describe(x) for x in db.scalars(select(PlanVersion).order_by(PlanVersion.number.desc()))],
        "drivers": [{"key": k, "label": label, "unit": unit, "group": group} for k, label, unit, _, group in DRIVERS],
        "metrics": [{"key": k, "label": label, "unit": unit, "kind": kind} for k, label, unit, kind in METRICS],
        "windows": WINDOWS,
        "months": monthly(d),
        "compare": compare(db),
        "watches": [describe_watch(w) for w in db.scalars(select(PlanWatch).order_by(PlanWatch.id))],
        "alert_to": shop.setting(db, ALERT_TO_KEY, ALERT_TO_DEFAULT),
        "alert_recipients": alert_recipients(db),
        "gate": gate(db),
        "sliders": sliders(db),
        "sensitivity": try_changes(db, {})["base"],
        "cash": cash(db),
    }


# Sensitivities (phase 2) -----------------------------------------------------------------------------------------

# The sliders: driver, low, high, step. Each moves one figure from the live plan; nothing is saved until the
# founder saves a new version.
SLIDERS = [
    ("margin_pct", 45, 65, 1),
    ("min_jobs_per_day", 6, 14, 1),
    ("order_value_pence", 4000, 6000, 100),
    ("route_day_pence", 14000, 19000, 500),
    ("one_hour_share_pct", 0, 50, 5),
    ("allowance_use_pct", 60, 100, 5),
    ("min_route_days", 4, 12, 1),
    ("presale_pct", 60, 140, 10),
]


def summary(d: dict) -> dict:
    """The figures a sensitivity moves: month one, the year, when the plan breaks even, and month-12 cash."""
    months = monthly(d)
    first_profit = next((m["month"] for m in months if m["operating_profit_pence"] > 0), None)
    payback = next((m["month"] for m in months if m["cumulative_pence"] >= 0), None)
    m1 = months[0]
    return {
        "month_one_profit_pence": m1["operating_profit_pence"],
        "year_profit_pence": sum(m["operating_profit_pence"] for m in months),
        "first_profitable_month": first_profit, "payback_month": payback,
        "month_twelve_cash_pence": months[-1]["closing_cash_pence"],
        "lowest_cash_pence": min(m["closing_cash_pence"] for m in months),
        "orders_per_route_day": m1["orders_per_route_day"],
        "gate_route_met": (m1["orders_per_route_day"] or 0) >= d["min_jobs_per_day"],
        "gate_margin_met": m1["committed_margin_pence"] >= m1["fixed_pence"],
        "members_month_one": m1["members"]["total"],
    }


def try_changes(db: Session, changes: dict) -> dict:
    """The live plan with `changes` applied, against the live plan as it is. "presale_pct" scales the founding members."""
    base = live_drivers(db)
    changes = dict(changes or {})
    pct = changes.pop("presale_pct", None)
    d = {**base, **_clean_drivers(changes)}
    if pct is not None:
        for t in TIERS:
            d[f"founding_{t}"] = _round(base[f"founding_{t}"] * float(pct) / 100)
    return {"base": summary(base), "tried": summary(d), "drivers": {k: d[k] for k in DEFAULTS if d[k] != base[k]}}


def sliders(db: Session) -> list[dict]:
    d = live_drivers(db)
    labels = dict((k, label) for k, label, _, _, _ in DRIVERS)
    out = []
    for key, low, high, step in SLIDERS:
        if key == "presale_pct":
            out.append({"key": key, "label": "Founding pre-sale achieved (% of plan)", "unit": "pct", "low": low, "high": high,
                        "step": step, "value": 100})
        else:
            out.append({"key": key, "label": labels[key], "unit": UNITS[key], "low": low, "high": high, "step": step, "value": d[key]})
    return out


# Cash view (phase 2) ---------------------------------------------------------------------------------------------

BANK_KEY = "plan.bank"
CASH_DAYS = 90


def bank(db: Session) -> dict | None:
    row = db.get(SiteSetting, BANK_KEY)
    return json.loads(row.value) if row and row.value else None


def set_bank(db: Session, pence, on: str | None, by: str) -> dict:
    try:
        value = int(round(float(pence)))
        day = date.fromisoformat(on) if on else local_now().date()
    except (TypeError, ValueError) as e:
        raise PlanError("Give the balance in pounds and the date it was on.") from e
    data = {"pence": value, "on": day.isoformat(), "by": by[:120], "at": local_now().isoformat(timespec="minutes")}
    row = db.get(SiteSetting, BANK_KEY) or SiteSetting(key=BANK_KEY)
    row.value = json.dumps(data)
    db.add(row)
    db.commit()
    return data


def cash(db: Session, today: date | None = None) -> dict:
    """Money in and out over the last 30 days, what's expected over the next 90, and the runway from the bank balance
    typed in. LAVE OS can't see the bank, so the balance is the founder's figure on a date."""
    from app.models import OrderPayment, PartnerStatement, ShopOrder
    today = today or local_now().date()
    d = live_drivers(db)
    since = _dt(today - timedelta(days=30))
    orders_in = db.scalar(select(func.coalesce(func.sum(OrderPayment.amount_pence), 0)).where(
        OrderPayment.status == "succeeded", OrderPayment.created_at >= since)) or 0
    shop_in = db.scalar(select(func.coalesce(func.sum(ShopOrder.total_pence), 0)).where(
        ShopOrder.paid_at.is_not(None), ShopOrder.paid_at >= since)) or 0
    members = _members_now(db)
    month_fees = sum(members[t] * d[f"price_{t}"] for t in TIERS)
    fixed_month = d["overheads_pence"] + d["storage_unit_pence"] + d["founder_salary_pence"] + d["experiences_pence"]
    recent = actual(db, today - timedelta(days=30), today + timedelta(days=1))
    route_month = recent["route_days"] * d["route_day_pence"]
    partner_paid = db.scalar(select(func.coalesce(func.sum(PartnerStatement.gross_pence), 0)).where(
        PartnerStatement.paid_on.is_not(None), PartnerStatement.paid_on >= today - timedelta(days=30))) or 0
    last_30 = {"orders_pence": orders_in, "shop_pence": shop_in, "membership_pence": month_fees,
               "partners_pence": -partner_paid, "routes_pence": -route_month, "fixed_pence": -fixed_month}
    last_30["net_pence"] = sum(last_30.values())

    horizon = today + timedelta(days=CASH_DAYS)
    open_statements = db.scalars(select(PartnerStatement).where(PartnerStatement.status == "open")).all()
    due = [{"ref": s.ref, "partner": s.partner.name, "due_on": s.due_on.isoformat() if s.due_on else None,
            "gross_pence": s.gross_pence} for s in open_statements if not s.due_on or s.due_on <= horizon]
    months_ahead = CASH_DAYS / (365 / 12)
    # The next 90 days repeat the last 30 (orders, shop, partners, route days); membership fees and fixed costs at
    # today's members and the plan's costs; partner statements already open at what they say.
    ahead = {
        "membership_pence": round(month_fees * months_ahead),
        "orders_pence": round(orders_in * months_ahead), "shop_pence": round(shop_in * months_ahead),
        "partners_open_pence": -sum(s["gross_pence"] for s in due),
        "partners_more_pence": -round(partner_paid * months_ahead),
        "routes_pence": -round(route_month * months_ahead), "fixed_pence": -round(fixed_month * months_ahead),
    }
    ahead["net_pence"] = sum(ahead.values())
    b = bank(db)
    runway = None
    if b:
        weekly_out = (fixed_month + route_month + partner_paid) * 12 / 52
        weekly_in = (month_fees + orders_in + shop_in) * 12 / 52
        burn = weekly_out - weekly_in
        runway = {"balance_pence": b["pence"], "on": b["on"],
                  "in_90_days_pence": b["pence"] + ahead["net_pence"],
                  "weekly_burn_pence": round(burn),
                  "weeks": round(b["pence"] / burn, 1) if burn > 0 else None,
                  "cash_positive": burn <= 0,
                  "fixed_weeks_covered": round(b["pence"] / (fixed_month * 12 / 52), 1) if fixed_month else None}
    return {"last_30": last_30, "next_90": ahead, "statements_due": due, "bank": b, "runway": runway,
            "members": {**members, "total": sum(members.values())}}
