"""Paying partners, and how well they do (Admin → Partners → Statements). Phase 3 of the "LAVE Partners" spec.

At the end of each invoice period (weekly or monthly, set per partner) LAVE OS draws up a statement: every item the
partner returned up to the period's end that isn't on an earlier statement, at the cost fixed when it was sent, less
credits agreed for incidents (only once agreed with the partner), plus any adjustments such as an express surcharge;
VAT on top when the partner is registered. The founder types in the partner's invoice, sees any difference line by
line, then marks it paid, which locks it. Statements export as CSV for the accountant.

The scorecard and Profitability's partner costs read the same fixed costs, so the numbers always agree.
"""
import csv
import io
import re
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Partner, PartnerBatch, PartnerIncident, PartnerItem, PartnerStatement, PartnerStatus
from app.services import partners
from app.services.clock import local_now

VAT_BP = 2000  # UK standard rate
DEFAULT_TERMS_DAYS = 30  # when the partner's payment terms aren't set
BILLABLE = ("back", "passed", "rework", "incident")  # returned to LAVE; refused items cost nothing
DUE_SOON = timedelta(days=3)


class StatementError(ValueError):
    pass


# Periods -------------------------------------------------------------------------------------------------------


def period(p: Partner, day: date) -> tuple[date, date]:
    """The invoice period holding `day`: Monday to Sunday for weekly partners, the calendar month for monthly."""
    if p.invoice_cycle == "weekly":
        start = day - timedelta(days=day.weekday())
        return start, start + timedelta(days=6)
    start = day.replace(day=1)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt - timedelta(days=1)


def last_complete_period(p: Partner, today: date) -> tuple[date, date]:
    start, _ = period(p, today)
    return period(p, start - timedelta(days=1))


# What's owed ---------------------------------------------------------------------------------------------------


def _end_dt(d: date) -> datetime:
    return datetime.combine(d + timedelta(days=1), datetime.min.time())


def unbilled_items(db: Session, p: Partner, up_to: date) -> list[PartnerItem]:
    return db.scalars(select(PartnerItem).join(PartnerBatch).where(
        PartnerBatch.partner_id == p.id, PartnerItem.status.in_(BILLABLE), PartnerItem.statement_id.is_(None),
        PartnerItem.back_at.is_not(None), PartnerItem.back_at < _end_dt(up_to)).order_by(PartnerItem.back_at)).all()


def unbilled_credits(db: Session, p: Partner, up_to: date) -> list[PartnerIncident]:
    return db.scalars(select(PartnerIncident).where(
        PartnerIncident.partner_id == p.id, PartnerIncident.status == "agreed", PartnerIncident.statement_id.is_(None),
        PartnerIncident.credit_pence > 0, PartnerIncident.agreed_at < _end_dt(up_to)).order_by(PartnerIncident.id)).all()


def _totals(st: PartnerStatement) -> None:
    lines = sum(i.cost_pence or 0 for i in st.items)
    credits = sum(c.credit_pence or 0 for c in st.credits)
    adjust = sum(a.get("pence", 0) for a in st.adjustments or [])
    st.net_pence = lines - credits + adjust
    st.vat_rate_bp = VAT_BP if st.partner.vat_registered else 0
    st.vat_pence = round(st.net_pence * st.vat_rate_bp / 10000)
    st.gross_pence = st.net_pence + st.vat_pence
    terms = st.partner.payment_terms_days
    st.due_on = st.period_end + timedelta(days=DEFAULT_TERMS_DAYS if terms is None else terms)


def _open(st: PartnerStatement) -> None:
    if st.status != "open":
        raise StatementError("This statement is paid and locked.")


def draw_up(db: Session, p: Partner, period_start: date, by: str = "") -> PartnerStatement:
    """Create the statement for the period starting `period_start` (or refresh it while it's open): it takes every
    returned item and agreed credit up to the period's end that isn't on another statement."""
    start, end = period(p, period_start)
    st = db.scalar(select(PartnerStatement).where(PartnerStatement.partner_id == p.id, PartnerStatement.period_start == start))
    if st:
        _open(st)
    else:
        st = PartnerStatement(partner_id=p.id, period_start=start, period_end=end, adjustments=[], invoice_lines=[])
        st.partner = p
        db.add(st)
        db.flush()
        partners.note(db, p, f"Statement {st.ref} drawn up for {start:%d %b} to {end:%d %b %Y}.", by or "LAVE OS")
    for i in unbilled_items(db, p, end):
        i.statement_id = st.id
    for c in unbilled_credits(db, p, end):
        c.statement_id = st.id
    db.flush()
    db.refresh(st)
    _totals(st)
    db.commit()
    return st


def add_adjustment(db: Session, st: PartnerStatement, label: str, pence: int, by: str) -> PartnerStatement:
    _open(st)
    label = (label or "").strip()[:200]
    if not label:
        raise StatementError("Say what the adjustment is for.")
    if not pence:
        raise StatementError("Give an amount: positive adds to what LAVE owes, negative takes off.")
    st.adjustments = list(st.adjustments or []) + [{"label": label, "pence": int(pence), "by": by,
                                                     "at": local_now().isoformat(timespec="minutes")}]
    _totals(st)
    db.commit()
    return st


def remove_adjustment(db: Session, st: PartnerStatement, index: int) -> PartnerStatement:
    _open(st)
    adj = list(st.adjustments or [])
    if not 0 <= index < len(adj):
        raise StatementError("No such adjustment.")
    adj.pop(index)
    st.adjustments = adj
    _totals(st)
    db.commit()
    return st


def remove_item(db: Session, st: PartnerStatement, item_id: int) -> PartnerStatement:
    """Hold an item over to the next statement (it was billed late, or is disputed)."""
    _open(st)
    item = next((i for i in st.items if i.id == item_id), None)
    if not item:
        raise StatementError("That item isn't on this statement.")
    item.statement_id = None
    db.flush()
    db.refresh(st)
    _totals(st)
    db.commit()
    return st


# The partner's invoice -----------------------------------------------------------------------------------------

_LINE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9-]*)\s*[,;\t ]\s*£?\s*(-?\d+(?:\.\d{1,2})?)\s*$")


def parse_lines(text: str) -> list[dict]:
    """Lines from the partner's invoice, one per item: "LV-7K2M9P-01, 4.95" (comma, tab or space; £ optional)."""
    out = []
    for n, raw in enumerate((text or "").splitlines(), 1):
        if not raw.strip():
            continue
        m = _LINE.match(raw)
        if not m:
            raise StatementError(f"Line {n} should be a tag and an amount, like LV-7K2M9P-01, 4.95.")
        out.append({"tag": m.group(1).upper(), "pence": round(float(m.group(2)) * 100)})
    return out


def record_invoice(db: Session, st: PartnerStatement, invoice_ref: str, total_pence: int | None,
                   lines_text: str | None = None) -> PartnerStatement:
    _open(st)
    st.invoice_ref = (invoice_ref or "").strip()[:80]
    st.invoice_total_pence = total_pence
    if lines_text is not None:
        st.invoice_lines = parse_lines(lines_text)
    db.commit()
    return st


def compare(st: PartnerStatement) -> dict:
    """The partner's invoice against the statement: the total, and item by item where their lines were given."""
    out = {"invoice_total_pence": st.invoice_total_pence, "statement_gross_pence": st.gross_pence,
           "difference_pence": (st.invoice_total_pence - st.gross_pence) if st.invoice_total_pence is not None else None,
           "lines": []}
    if not st.invoice_lines:
        return out
    ours = {i.garment.tag_code: i.cost_pence or 0 for i in st.items}
    theirs: dict[str, int] = {}
    for line in st.invoice_lines:
        theirs[line["tag"]] = theirs.get(line["tag"], 0) + line["pence"]
    for tag in sorted(set(ours) | set(theirs)):
        a, b = ours.get(tag), theirs.get(tag)
        if a != b:
            out["lines"].append({"tag": tag, "ours_pence": a, "theirs_pence": b,
                                 "problem": "Not on their invoice" if b is None else "Not on our statement" if a is None
                                 else "Different amount"})
    return out


def mark_paid(db: Session, st: PartnerStatement, paid_on: str | None, ref: str, by: str) -> PartnerStatement:
    _open(st)
    try:
        st.paid_on = date.fromisoformat(paid_on) if paid_on else local_now().date()
    except ValueError as e:
        raise StatementError("Check the payment date.") from e
    st.paid_ref, st.paid_by, st.status = (ref or "").strip()[:120], by[:120], "paid"
    partners.note(db, st.partner, f"Statement {st.ref} paid: £{st.gross_pence / 100:,.2f}"
                  f"{f' (ref {st.paid_ref})' if st.paid_ref else ''}.", by)
    db.commit()
    return st


# Daily: draw up last period's statements, and remind about payments due -------------------------------------


def daily(db: Session, today: date | None = None) -> dict:
    from app.services import alerts, digest, shop
    today = today or local_now().date()
    drawn, reminded = [], []
    for p in db.scalars(select(Partner).where(Partner.status != PartnerStatus.prospect)).all():
        start, end = last_complete_period(p, today)
        exists = db.scalar(select(PartnerStatement.id).where(PartnerStatement.partner_id == p.id,
                                                            PartnerStatement.period_start == start))
        if not exists and (unbilled_items(db, p, end) or unbilled_credits(db, p, end)):
            st = draw_up(db, p, start)
            drawn.append(st.ref)
            detail = (f"{p.name}: £{st.gross_pence / 100:,.2f} for {start:%d %b} to {end:%d %b %Y}, due {st.due_on:%d %b}. "
                      "Check their invoice against it in Admin → Partners → Statements.")
            if not digest.note("Partners", f"Statement {st.ref} ready", detail):
                alerts.report(f"Partner statement {st.ref} ready", detail)
    for st in db.scalars(select(PartnerStatement).where(PartnerStatement.status == "open",
                                                        PartnerStatement.due_on <= today + DUE_SOON)).all():
        key = f"partner_statement_due:{st.id}:{st.due_on}"
        if shop.setting(db, key):
            continue
        shop.set_setting(db, key, today.isoformat())
        db.commit()
        detail = f"{st.partner.name}: £{st.gross_pence / 100:,.2f} due {st.due_on:%d %b %Y}. Mark it paid in Admin → Partners."
        if not digest.note("Payments due", f"Statement {st.ref} due {st.due_on:%d %b}", detail):
            alerts.report(f"Partner statement {st.ref} due {st.due_on:%d %b}", detail)
        reminded.append(st.ref)
    return {"drawn": drawn, "reminded": reminded}


# Export and display --------------------------------------------------------------------------------------------


def csv_text(st: PartnerStatement) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Statement", st.ref, "Partner", st.partner.name, "Period", st.period_start.isoformat(), st.period_end.isoformat()])
    w.writerow([])
    w.writerow(["Type", "Date", "Tag", "Order", "Item", "Service", "Batch", "How worked out", "Amount (£)"])
    for i in st.items:
        g = i.garment
        w.writerow(["Item", i.back_at.date().isoformat() if i.back_at else "", g.tag_code, g.order.ref, g.description,
                    g.service.title if g.service else "", i.batch.ref, i.cost_basis, f"{(i.cost_pence or 0) / 100:.2f}"])
    for c in st.credits:
        w.writerow(["Credit", c.agreed_at.date().isoformat() if c.agreed_at else "", c.item.garment.tag_code if c.item else "",
                    "", c.description, c.kind, c.item.batch.ref if c.item else "", "Agreed incident credit",
                    f"{-(c.credit_pence or 0) / 100:.2f}"])
    for a in st.adjustments or []:
        w.writerow(["Adjustment", (a.get("at") or "")[:10], "", "", a["label"], "", "", "", f"{a['pence'] / 100:.2f}"])
    w.writerow([])
    w.writerow(["Net", "", "", "", "", "", "", "", f"{st.net_pence / 100:.2f}"])
    w.writerow([f"VAT {st.vat_rate_bp / 100:g}%", "", "", "", "", "", "", "", f"{st.vat_pence / 100:.2f}"])
    w.writerow(["Gross", "", "", "", "", "", "", "", f"{st.gross_pence / 100:.2f}"])
    w.writerow(["Due", st.due_on.isoformat() if st.due_on else ""])
    if st.status == "paid":
        w.writerow(["Paid", st.paid_on.isoformat() if st.paid_on else "", st.paid_ref])
    return out.getvalue()


def _iso(v):
    return v.isoformat(timespec="minutes") if isinstance(v, datetime) else (v.isoformat() if v else None)


def describe(st: PartnerStatement, full: bool = False) -> dict:
    today = local_now().date()
    out = {"id": st.id, "ref": st.ref, "partner_id": st.partner_id, "partner": st.partner.name,
           "cycle": st.partner.invoice_cycle, "period_start": _iso(st.period_start), "period_end": _iso(st.period_end),
           "status": st.status, "items": len(st.items), "net_pence": st.net_pence, "vat_pence": st.vat_pence,
           "gross_pence": st.gross_pence, "due_on": _iso(st.due_on), "paid_on": _iso(st.paid_on),
           "overdue": st.status == "open" and bool(st.due_on) and st.due_on < today,
           "invoice_ref": st.invoice_ref, "invoice_total_pence": st.invoice_total_pence}
    if not full:
        return out
    out["lines"] = [{"id": i.id, "tag": i.garment.tag_code, "order_id": i.garment.order_id, "order_ref": i.garment.order.ref,
                     "description": i.garment.description, "service": i.garment.service.title if i.garment.service else "",
                     "batch_id": i.batch_id, "batch_ref": i.batch.ref, "back_at": _iso(i.back_at), "rework": i.rework,
                     "status": i.status, "cost_pence": i.cost_pence, "cost_basis": i.cost_basis,
                     "revenue_pence": i.revenue_pence} for i in st.items]
    out["credits"] = [{"id": c.id, "kind": c.kind, "description": c.description, "credit_pence": c.credit_pence,
                       "tag": c.item.garment.tag_code if c.item else None, "agreed_at": _iso(c.agreed_at)} for c in st.credits]
    out["adjustments"] = st.adjustments or []
    out["lines_pence"] = sum(i.cost_pence or 0 for i in st.items)
    out["credits_pence"] = sum(c.credit_pence or 0 for c in st.credits)
    out["unpriced"] = [i.garment.tag_code for i in st.items if i.cost_pence is None]
    out |= {"vat_rate_bp": st.vat_rate_bp, "invoice_lines": st.invoice_lines or [], "compare": compare(st),
            "paid_ref": st.paid_ref, "paid_by": st.paid_by, "notes": st.notes,
            "payment_terms_days": st.partner.payment_terms_days}
    return out


# Scorecard -----------------------------------------------------------------------------------------------------


def _pct(n: int, d: int) -> float | None:
    return round(n * 100 / d, 1) if d else None


def scorecard(db: Session, p: Partner, days: int, today: date | None = None) -> dict:
    """The last `days` days at this partner: on time, count accuracy, quality first time, incidents, cost."""
    today = today or local_now().date()
    since = datetime.combine(today - timedelta(days=days - 1), datetime.min.time())
    back = db.scalars(select(PartnerItem).join(PartnerBatch).where(
        PartnerBatch.partner_id == p.id, PartnerItem.back_at >= since)).all()
    on_time = sum(1 for i in back if i.batch.due_on and i.back_at.date() <= i.batch.due_on)
    batches = db.scalars(select(PartnerBatch).where(PartnerBatch.partner_id == p.id, PartnerBatch.sent_at >= since,
                                                    PartnerBatch.confirmed_count.is_not(None))).all()
    matched = sum(1 for b in batches if b.confirmed_count == sum(1 for i in b.items if i.status != "packed"))
    checked = [i for i in back if not i.rework and i.checked_at and i.status in ("passed", "rework")]
    passed = sum(1 for i in checked if i.status == "passed")
    incidents = db.scalar(select(func.count()).select_from(PartnerIncident).where(
        PartnerIncident.partner_id == p.id, PartnerIncident.created_at >= since)) or 0
    cost = sum(i.cost_pence or 0 for i in back)
    revenue = sum(i.revenue_pence or 0 for i in back)
    return {"days": days, "items_back": len(back), "on_time_pct": _pct(on_time, len(back)),
            "count_accuracy_pct": _pct(matched, len(batches)), "batches_counted": len(batches),
            "quality_pass_pct": _pct(passed, len(checked)), "items_checked": len(checked),
            "incidents": incidents, "incidents_per_100": round(incidents * 100 / len(back), 1) if back else None,
            "cost_pence": cost, "avg_cost_pence": round(cost / len(back)) if back else None,
            "cost_share_pct": _pct(cost, revenue), "items_per_week": round(len(back) * 7 / days, 1),
            "spend_per_week_pence": round(cost * 7 / days), "spend_per_month_pence": round(cost * 30 / days)}


def partner_costs(db: Session, days: int = 30, today: date | None = None) -> dict:
    """For Profitability (admins): what partners actually cost against LAVE's price, by service, over `days`."""
    today = today or local_now().date()
    since = datetime.combine(today - timedelta(days=days - 1), datetime.min.time())
    rows: dict[str, dict] = {}
    by_partner: dict[str, dict] = {}
    for i in db.scalars(select(PartnerItem).where(PartnerItem.back_at >= since, PartnerItem.status.in_(BILLABLE))):
        svc = i.garment.service.title if i.garment.service else "No service"
        for bucket, key in ((rows, svc), (by_partner, i.batch.partner.name)):
            r = bucket.setdefault(key, {"name": key, "items": 0, "revenue_pence": 0, "cost_pence": 0})
            r["items"] += 1
            r["revenue_pence"] += i.revenue_pence or 0
            r["cost_pence"] += i.cost_pence or 0
    def finish(r):
        r["left_pence"] = r["revenue_pence"] - r["cost_pence"]
        r["cost_share_pct"] = _pct(r["cost_pence"], r["revenue_pence"])
        r["avg_cost_pence"] = round(r["cost_pence"] / r["items"]) if r["items"] else None
        return r
    services = sorted((finish(r) for r in rows.values()), key=lambda r: -r["cost_pence"])
    total = finish({"name": "All", "items": sum(r["items"] for r in services),
                    "revenue_pence": sum(r["revenue_pence"] for r in services),
                    "cost_pence": sum(r["cost_pence"] for r in services)})
    return {"days": days, "services": services, "partners": sorted((finish(r) for r in by_partner.values()),
                                                                   key=lambda r: -r["cost_pence"]), "total": total}
