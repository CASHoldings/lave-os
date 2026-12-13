"""Membership allowances, applied when an order is itemised (Stanley, 13 December 2026).

Each month a member's plan includes some items at no charge (app/plans.py): Essence 1 laundry bag; Elevate 2 bags
and 1 repair or alteration; Éclat 4 bags, 2 repairs or alterations and 1 bedding set. When staff add an item that
qualifies to an active member's order, and the month's allowance isn't used up, the item's price is covered:

- a bag up to the 6 kg allowance bag's price (a larger bag pays the difference);
- a repair or alteration up to the repair cap (default £30; bigger work pays the difference);
- a bed set in full.

The covered amount is kept on the item (allowance_pence) so it still counts towards the minimum order, and so Plan
vs actual can measure real allowance use. Storage boxes are held, not itemised, so they aren't counted here.
A month is the calendar month the order was booked in.
"""
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Garment, Membership, MembershipStatus, Order, Service
from app.services import delivery

LIMITS = {
    "essence": {"bag": 1},
    "elevate": {"bag": 2, "repair": 1},
    "eclat": {"bag": 4, "repair": 2, "bedding": 1},
}
KIND_LABELS = {"bag": "Laundry bag", "repair": "Repair or alteration", "bedding": "Bedding set"}
REPAIR_CAP_KEY = "allowance.repair_cap_pence"
REPAIR_CAP_DEFAULT = 3000
ALLOWANCE_BAG = "Medium bag (up to 6 kg)"


def kind_of(service: Service | None) -> str | None:
    if not service:
        return None
    category = (service.product_category or "").strip().lower()
    if category == "wash & fold bags":
        return "bag"
    if category in ("repairs", "alterations"):
        return "repair"
    if category == "bed linen" and service.name.lower().startswith("bed set"):
        return "bedding"
    return None


def _month(when: datetime) -> tuple[datetime, datetime]:
    start = datetime(when.year, when.month, 1)
    end = datetime(when.year + when.month // 12, when.month % 12 + 1, 1)
    return start, end


def used(db: Session, client_id: int, kind: str, when: datetime, excluding: int | None = None) -> int:
    start, end = _month(when)
    q = select(func.count()).select_from(Garment).join(Order).where(
        Order.client_id == client_id, Order.created_at >= start, Order.created_at < end, Garment.allowance_kind == kind)
    if excluding:
        q = q.where(Garment.id != excluding)
    return db.scalar(q) or 0


def _cap(db: Session, kind: str, price: int) -> int:
    from app.services import shop
    if kind == "bag":
        bag = db.scalar(select(Service).where(Service.name == ALLOWANCE_BAG))
        return min(price, bag.price_pence) if bag else price
    if kind == "repair":
        try:
            cap = int(shop.setting(db, REPAIR_CAP_KEY, str(REPAIR_CAP_DEFAULT)))
        except ValueError:
            cap = REPAIR_CAP_DEFAULT
        return min(price, cap)
    return price


def apply(db: Session, order: Order, g: Garment) -> None:
    """Cover `g` from the member's allowance if it qualifies and there's some left this month. Call after the price
    is set and before commit. Undoes any earlier cover first, so it is safe to call again after a service change."""
    if g.allowance_pence:
        g.price_pence += g.allowance_pence
    g.allowance_kind, g.allowance_pence = "", 0
    level = delivery.member_level(order.client)
    kind = kind_of(g.service)
    if not level or not kind:
        return
    limit = LIMITS.get(level, {}).get(kind, 0)
    when = order.created_at or datetime.now()
    if used(db, order.client_id, kind, when, excluding=g.id) >= limit:
        return
    cover = _cap(db, kind, g.price_pence)
    if cover <= 0:
        return
    g.allowance_kind, g.allowance_pence = kind, cover
    g.price_pence -= cover


def usage(db: Session, client_id: int, plan: str, when: datetime) -> list[dict]:
    """What a member has used of this month's allowance."""
    return [{"kind": k, "label": KIND_LABELS[k], "used": used(db, client_id, k, when), "limit": n}
            for k, n in LIMITS.get(plan, {}).items()]


def month_use(db: Session, start: datetime, end: datetime) -> dict:
    """For Plan vs actual: covered items against what active members were entitled to, overall and by tier."""
    rows = db.execute(select(Membership.plan, Garment.allowance_kind, func.count())
                      .select_from(Garment).join(Order).join(Membership, Membership.client_id == Order.client_id)
                      .where(Order.created_at >= start, Order.created_at < end, Garment.allowance_kind != "")
                      .group_by(Membership.plan, Garment.allowance_kind)).all()
    counts: dict[str, int] = {}
    for plan, _kind, n in rows:
        counts[plan.value] = counts.get(plan.value, 0) + n
    members: dict[str, int] = {}
    for plan, in db.execute(select(Membership.plan).where(
            Membership.status.in_([MembershipStatus.active, MembershipStatus.past_due]), Membership.created_at < end)):
        members[plan.value] = members.get(plan.value, 0) + 1
    by_tier = {}
    for tier, limits in LIMITS.items():
        entitled = members.get(tier, 0) * sum(limits.values())
        by_tier[tier] = {"used": counts.get(tier, 0), "entitled": entitled,
                         "pct": round(100 * counts.get(tier, 0) / entitled) if entitled else None}
    total_used = sum(v["used"] for v in by_tier.values())
    total_entitled = sum(v["entitled"] for v in by_tier.values())
    return {"by_tier": by_tier, "used": total_used, "entitled": total_entitled,
            "pct": round(100 * total_used / total_entitled) if total_entitled else None}
