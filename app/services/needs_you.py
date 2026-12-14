"""Today → "Needs you": everything waiting on a person, in one list (Stanley, 14 December 2026).

Each line links to the screen where it's dealt with. Admin-only lines (money, partners, the plan) are left out for
other staff. Nothing here changes anything; it only counts.
"""
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (ClientGesture, Order, OrderStatus, Partner, PartnerStatement, PartnerStatus, PlanWatch,
                        ShopOrder, ShopOrderStatus)

STUCK_DAYS = 3  # an order in the atelier that hasn't moved for this long
ATELIER = [OrderStatus.collected, OrderStatus.inspected, OrderStatus.in_care, OrderStatus.quality_check]


def _n(word: str, n: int) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def lines(db: Session, today: date, admin: bool) -> list[dict]:
    from app.services import members, partner_statements, partners
    out = []
    call = db.scalar(select(func.count()).select_from(Order).where(Order.status == OrderStatus.awaiting_customer_call)) or 0
    if call:
        out.append({"text": f"{_n('client', call)} to call about a changed order", "href": "#/orders?status=awaiting_customer_call"})
    stuck_before = today - timedelta(days=STUCK_DAYS)
    stuck = db.scalar(select(func.count()).select_from(Order).where(Order.status.in_(ATELIER), Order.updated_at < stuck_before)) or 0
    if stuck:
        out.append({"text": f"{_n('order', stuck)} in the atelier with no change for {STUCK_DAYS}+ days", "href": "#/orders"})
    gestures = db.scalar(select(func.count()).select_from(ClientGesture).where(
        ClientGesture.status == "suggested", ClientGesture.on_day >= today,
        ClientGesture.on_day <= today + timedelta(days=members.REMIND_DAYS))) or 0
    if gestures:
        out.append({"text": f"{_n('birthday gesture', gestures)} to approve", "href": "#/today"})
    pack = db.scalar(select(func.count()).select_from(ShopOrder).where(ShopOrder.status == ShopOrderStatus.paid)) or 0
    if pack:
        out.append({"text": f"{_n('Apothecary order', pack)} to pack", "href": "#/shop"})
    if not admin:
        return out
    due = db.scalars(select(PartnerStatement).where(PartnerStatement.status == "open",
                                                    PartnerStatement.due_on <= today + partner_statements.DUE_SOON)).all()
    if due:
        total = sum(s.gross_pence or 0 for s in due)
        out.append({"text": f"{_n('partner statement', len(due))} to pay soon (£{total / 100:,.2f})",
                    "href": "#/partners/statements?status=open"})
    for p in db.scalars(select(Partner).where(Partner.status.in_([PartnerStatus.onboarding, PartnerStatus.testing]))):
        left = len(partners.outstanding(p))
        out.append({"text": f"{p.name}: {_n('onboarding step', left)} left before approval" if left
                    else f"{p.name}: onboarding done, ready to approve", "href": f"#/partners/{p.id}"})
    crossed = db.scalars(select(PlanWatch).where(PlanWatch.active.is_(True), PlanWatch.crossed.is_(True))).all()
    if crossed:
        from app.services import plan
        names = ", ".join(plan.METRIC_LABELS.get(w.metric, w.metric) for w in crossed)
        out.append({"text": f"Watchlist: {names}", "href": "#/plan"})
    return out
