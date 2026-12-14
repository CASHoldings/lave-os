"""Sending items to partners and getting them back (Admin → Partners → Batches). Phase 2 of the "LAVE Partners" spec.

A batch is one hand-off to one partner, made whenever it's needed. Staff pack it by scanning tags (loose, or into
sealed numbered bags), send it, record the count the partner confirmed, scan the items back, and quality-check each
one: pass moves it to Ready, fail sends it back to the same partner as rework, and damage or loss is an incident.

What a partner sees (the manifest, the manifest email) carries LAVE tags and the care details only: never a client's
name, address or contact details, and no order references. The client sees none of this: their order reads In care.
Each item's cost is fixed when the batch is sent (services/partners.cost), so a later rate change never rewrites it.
"""
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (Garment, ItemStatus, OrderStatus, Partner, PartnerBatch, PartnerIncident, PartnerItem,
                        PartnerRole, PartnerStatus)
from app.services import partners
from app.services.clock import local_now

DEFAULT_TURNAROUND = 2  # working days, when the partner's profile doesn't say
ACTIVE = ("packed", "at_partner", "back")  # an item in one of these can't go in another batch
INCIDENT_KINDS = {"damage": "Damage", "loss": "Loss", "treatment": "Treatment failure", "other": "Other"}
INCIDENT_STATUSES = ("open", "agreed", "declined", "closed")
ITEM_LABELS = {"packed": "Packed", "at_partner": "At partner", "back": "Back: to check", "passed": "Passed",
               "rework": "Failed: rework", "incident": "Incident", "rejected": "Refused by partner"}
BLOCKED_ORDERS = (OrderStatus.awaiting_customer_call, OrderStatus.cancelled, OrderStatus.delivered,
                  OrderStatus.out_for_delivery)


class BatchError(ValueError):
    pass


def _move(db: Session, g: Garment, to: ItemStatus, staff_id: int | None, by: str) -> None:
    from app.services import tracking
    try:
        tracking.move(db, g, to, staff_id, by)
    except HTTPException as e:
        raise BatchError(e.detail) from e


def _log_order(db: Session, g: Garment, status: str, text: str, staff_id: int | None) -> None:
    from app.services import orders as order_svc
    order_svc.log(db, g.order, status, text, staff_id, garment_id=g.id, visible=False)  # never shown to the client


# Dates ---------------------------------------------------------------------------------------------------------


def due_date(db: Session, p: Partner, start: date, express: bool = False) -> date:
    """Hand-off day + the partner's turnaround in working days: weekends, bank holidays and days the founder has
    closed don't count."""
    from app.services import delivery
    days = (p.express_days if express and p.express_days else p.turnaround_days) or DEFAULT_TURNAROUND
    closed = delivery.closed_days(db, start, start + timedelta(days=days * 3 + 14))
    d = start
    while days > 0:
        d += timedelta(days=1)
        if d.weekday() < 5 and d not in closed:
            days -= 1
    return d


# Building a batch ----------------------------------------------------------------------------------------------


def suggest_partner(db: Session) -> Partner | None:
    """The approved primary; the secondary when the primary is paused or not yet approved."""
    approved = db.scalars(select(Partner).where(Partner.status == PartnerStatus.approved).order_by(Partner.id)).all()
    order = {PartnerRole.primary: 0, PartnerRole.secondary: 1, PartnerRole.specialist: 2}
    return min(approved, key=lambda p: order[p.role]) if approved else None


def create(db: Session, p: Partner, by: str, express: bool = False, notes: str = "") -> PartnerBatch:
    if not partners.can_receive(p):
        raise BatchError(f"{p.name} isn't approved yet, so it can't be sent items. Finish onboarding first.")
    b = PartnerBatch(partner_id=p.id, express=bool(express), notes=(notes or "").strip()[:2000],
                     due_on=due_date(db, p, local_now().date(), bool(express)))
    b.partner = p
    db.add(b)
    db.commit()
    return b


def _draft(b: PartnerBatch) -> None:
    if b.status != "draft":
        raise BatchError("This batch has been sent: its items can't change now.")


def _garment(db: Session, tag: str) -> Garment:
    tag = (tag or "").strip().upper()
    g = db.scalar(select(Garment).where(Garment.tag_code == tag)) if tag else None
    if not g:
        raise BatchError(f"No item with tag {tag or '(blank)'}.")
    return g


def current(db: Session, g: Garment) -> PartnerItem | None:
    """The garment's latest trip to a partner, if any."""
    return db.scalar(select(PartnerItem).where(PartnerItem.garment_id == g.id).order_by(PartnerItem.id.desc()).limit(1))


def add_item(db: Session, b: PartnerBatch, tag: str, bag: str = "", instructions: str | None = None,
             quote_pence: int | None = None) -> tuple[PartnerItem, list[str]]:
    """Scan a tag into a draft batch. Returns the item and any warnings (outside the partner's scope, say)."""
    _draft(b)
    g = _garment(db, tag)
    if g.status not in (ItemStatus.inspected, ItemStatus.in_care):
        raise BatchError(f"{g.tag_code} is {g.status.value.replace('_', ' ')}: only inspected pieces, or pieces in care, "
                         "can go to a partner.")
    if g.order.status in BLOCKED_ORDERS:
        raise BatchError(f"Order {g.order.ref} is {g.order.status.value.replace('_', ' ')}: its pieces can't go out.")
    last = current(db, g)
    if last and last.status in ACTIVE:
        where = "already in this batch" if last.batch_id == b.id else f"in batch {last.batch.ref}"
        raise BatchError(f"{g.tag_code} is {where}.")
    if bag and bag not in [x["code"] for x in b.bags or []]:
        raise BatchError("No such bag in this batch.")
    if quote_pence is not None and quote_pence < 0:
        raise BatchError("A quote can't be negative.")
    warnings = []
    category = (g.service.product_category if g.service else "") or ""
    accepts = [a.lower() for a in b.partner.accepts or []]
    if accepts and category and category.lower() not in accepts:
        warnings.append(f"{b.partner.name} doesn't list {category} among what it takes. Check before sending.")
    rework = bool(last and last.status == "rework")
    if rework and last.batch.partner_id != b.partner_id:
        warnings.append(f"{g.tag_code} failed quality check at {last.batch.partner.name}: rework normally goes back there.")
    item = PartnerItem(garment_id=g.id, bag=bag, quote_pence=quote_pence, rework=rework,
                       charged=not (rework and last.partner_fault and last.batch.partner_id == b.partner_id),
                       instructions=(g.condition_notes if instructions is None else instructions or "").strip()[:2000])
    item.garment = g
    b.items.append(item)
    db.commit()
    return item, warnings


def remove_item(db: Session, b: PartnerBatch, item_id: int) -> None:
    _draft(b)
    item = _item(b, item_id)
    b.items.remove(item)
    db.commit()


def add_bag(db: Session, b: PartnerBatch, seal: str = "") -> dict:
    _draft(b)
    bags = list(b.bags or [])
    bag = {"code": f"{b.ref}-B{len(bags) + 1}", "seal": (seal or "").strip()[:40]}
    b.bags = bags + [bag]
    db.commit()
    return bag


def update(db: Session, b: PartnerBatch, data: dict) -> PartnerBatch:
    """Due date (until it's back), notes and express (while packing)."""
    if b.status in ("back", "cancelled"):
        raise BatchError("This batch is closed.")
    if "due_on" in data:
        try:
            due = date.fromisoformat(data["due_on"])
        except (TypeError, ValueError) as e:
            raise BatchError("Check the due date.") from e
        if b.sent_at and due < b.sent_at.date():
            raise BatchError("The due date can't be before the batch was sent.")
        b.due_on = due
    if "notes" in data:
        b.notes = str(data["notes"] or "").strip()[:2000]
    if "express" in data and b.status == "draft":
        b.express = bool(data["express"])
        if "due_on" not in data:
            b.due_on = due_date(db, b.partner, local_now().date(), b.express)
    db.commit()
    return b


def cancel(db: Session, b: PartnerBatch, by: str) -> None:
    _draft(b)
    b.status = "cancelled"
    b.items.clear()
    partners.note(db, b.partner, f"Batch {b.ref} cancelled before it was sent.", by)
    db.commit()


# Sending and receipt -------------------------------------------------------------------------------------------


def send(db: Session, b: PartnerBatch, staff_id: int | None, by: str) -> PartnerBatch:
    """Hand off: fix each item's cost, move each piece into care, and start the clock."""
    _draft(b)
    if not b.items:
        raise BatchError("Scan at least one item in first.")
    if not partners.can_receive(b.partner):
        raise BatchError(f"{b.partner.name} isn't approved, so it can't be sent items.")
    now = local_now()
    for item in b.items:
        g = item.garment
        if g.status == ItemStatus.inspected:
            _move(db, g, ItemStatus.in_care, staff_id, by)
        elif g.status != ItemStatus.in_care:
            raise BatchError(f"{g.tag_code} has moved on to {g.status.value.replace('_', ' ')}: take it out of the batch.")
        revenue = g.price_pence or (g.service.price_pence if g.service else None)
        item.revenue_pence = revenue
        if item.rework and not item.charged:
            item.cost_pence, item.cost_basis = 0, "Rework, partner's fault: free"
        else:
            c = partners.cost(b.partner, g.service, g.price_pence or None, item.quote_pence)
            item.cost_pence, item.cost_basis = c["pence"], ("Rework: " if item.rework else "") + c["detail"]
        item.status = "at_partner"
        _log_order(db, g, "partner_sent", f"{g.tag_code} sent to {b.partner.name} in {b.ref}, due {b.due_on}", staff_id)
    b.status, b.sent_at, b.sent_by = "sent", now, by[:120]
    if not b.due_on or b.due_on < now.date():
        b.due_on = due_date(db, b.partner, now.date(), b.express)
    partners.note(db, b.partner, f"Batch {b.ref} sent: {len(b.items)} item{'s' if len(b.items) != 1 else ''}, due {b.due_on}.", by)
    db.commit()
    return b


def confirm(db: Session, b: PartnerBatch, count: int, by: str) -> bool:
    """The count the partner confirmed on receipt. Returns True when it matches what was sent."""
    if b.status != "sent":
        raise BatchError("Only a batch that's with the partner can be confirmed.")
    if count is None or count < 0:
        raise BatchError("Give the count the partner confirmed.")
    sent = len([i for i in b.items if i.status != "packed"])
    b.confirmed_count, b.confirmed_at = count, local_now()
    match = count == sent
    partners.note(db, b.partner, f"Batch {b.ref}: partner counted {count} of {sent}" + ("." if match else ": MISMATCH."), by)
    if not match:
        from app.services import alerts
        alerts.report(f"Partner count mismatch on {b.ref}",
                      f"{b.partner.name} counted {count} items in batch {b.ref}; LAVE sent {sent}. Check it in Admin → Partners.")
    db.commit()
    return match


def reject(db: Session, b: PartnerBatch, item_id: int, reason: str, staff_id: int | None, by: str) -> PartnerItem:
    """The partner won't take an item (outside scope, or wants it assessed first). It comes back with the driver,
    costs nothing, and can go to another partner."""
    item = _item(b, item_id)
    if item.status != "at_partner":
        raise BatchError("Only an item that's at the partner can be refused.")
    item.status, item.cost_pence, item.note = "rejected", None, (reason or "").strip()[:1000]
    item.cost_basis = "Refused: not charged"
    _log_order(db, item.garment, "partner_refused", f"{item.garment.tag_code} refused by {b.partner.name}: {item.note}", staff_id)
    _maybe_back(b)
    db.commit()
    return item


def scan_back(db: Session, b: PartnerBatch, tag: str, staff_id: int | None, by: str) -> PartnerItem:
    """An item back from the partner goes to quality check."""
    if b.status not in ("sent", "back"):
        raise BatchError("This batch hasn't been sent.")
    g = _garment(db, tag)
    item = next((i for i in b.items if i.garment_id == g.id), None)
    if not item:
        raise BatchError(f"{g.tag_code} isn't in batch {b.ref}.")
    if item.status != "at_partner":
        raise BatchError(f"{g.tag_code} is already scanned back ({ITEM_LABELS[item.status].lower()}).")
    item.status, item.back_at = "back", local_now()
    if g.status == ItemStatus.in_care:
        _move(db, g, ItemStatus.quality_check, staff_id, by)
    _log_order(db, g, "partner_back", f"{g.tag_code} back from {b.partner.name}", staff_id)
    _maybe_back(b)
    db.commit()
    return item


def _maybe_back(b: PartnerBatch) -> None:
    if b.status == "sent" and not any(i.status in ("packed", "at_partner") for i in b.items):
        b.status, b.back_at = "back", local_now()


def check(db: Session, item: PartnerItem, passed: bool, staff_id: int | None, by: str, note: str = "",
          partner_fault: bool = True) -> PartnerItem:
    """Quality check of an item that's back. Pass: Ready. Fail: back into care, to go to the partner again as
    rework (free when it was the partner's fault)."""
    if item.status != "back":
        raise BatchError("Only an item that's back from the partner can be checked.")
    g = item.garment
    if g.status != ItemStatus.quality_check:
        raise BatchError(f"{g.tag_code} isn't at quality check.")
    item.checked_at = local_now()
    if passed:
        item.status = "passed"
        _move(db, g, ItemStatus.ready, staff_id, by)
    else:
        if not (note or "").strip():
            raise BatchError("Say what failed, for the partner.")
        item.status, item.note, item.partner_fault = "rework", note.strip()[:1000], bool(partner_fault)
        _move(db, g, ItemStatus.in_care, staff_id, by)
        _log_order(db, g, "partner_rework", f"{g.tag_code} failed quality check: {item.note}", staff_id)
    db.commit()
    return item


def follow_move(db: Session, g: Garment, to: ItemStatus) -> None:
    """A piece moved by scanning its tag (not from the batch page) keeps its partner trip in step: on to quality check
    means it's back from the partner; on to ready, it passed; back into care from quality check, it failed. Caller
    commits."""
    item = current(db, g)
    if not item:
        return
    if to == ItemStatus.quality_check and item.status == "at_partner":
        item.status, item.back_at = "back", local_now()
        _maybe_back(item.batch)
    elif to == ItemStatus.ready and item.status == "back":
        item.status, item.checked_at = "passed", local_now()
    elif to == ItemStatus.in_care and item.status == "back":
        item.status, item.checked_at = "rework", local_now()
        item.note = item.note or "Sent back to care from the tag page"


# Incidents -----------------------------------------------------------------------------------------------------


def report_incident(db: Session, p: Partner, item: PartnerItem | None, kind: str, description: str,
                    credit_pence: int | None, staff_id: int | None, by: str) -> PartnerIncident:
    if kind not in INCIDENT_KINDS:
        raise BatchError("Choose damage, loss, treatment failure or other.")
    if not (description or "").strip():
        raise BatchError("Describe what happened.")
    if credit_pence is not None and credit_pence < 0:
        raise BatchError("A credit can't be negative.")
    inc = PartnerIncident(partner_id=p.id, item_id=item.id if item else None, kind=kind, by=by[:120],
                          description=description.strip()[:4000], credit_pence=credit_pence,
                          log=[{"at": local_now().isoformat(timespec="minutes"), "by": by, "text": "Reported."}])
    db.add(inc)
    if item:
        if item.status in ("at_partner", "back"):
            item.status = "incident"
        _log_order(db, item.garment, "partner_incident", f"{item.garment.tag_code}: {INCIDENT_KINDS[kind].lower()} at "
                   f"{p.name}: {inc.description}", staff_id)
        b = item.batch
        _maybe_back(b)
    partners.note(db, p, f"Incident ({INCIDENT_KINDS[kind].lower()}){f' on {item.garment.tag_code}' if item else ''}: "
                  f"{inc.description}", by)
    from app.services import alerts
    alerts.report(f"Partner incident at {p.name}", f"{INCIDENT_KINDS[kind]}{f' on {item.garment.tag_code}' if item else ''}: "
                  f"{inc.description}. See Admin → Partners.")
    db.commit()
    return inc


def update_incident(db: Session, inc: PartnerIncident, data: dict, by: str) -> PartnerIncident:
    """Admins: the credit claimed or agreed, and the outcome. Agreed credits are what phase 3 takes off a statement."""
    entry = []
    if "credit_pence" in data:
        v = data["credit_pence"]
        try:
            credit = None if v in (None, "") else int(v)
        except (TypeError, ValueError) as e:
            raise BatchError("Check the credit.") from e
        if credit is not None and credit < 0:
            raise BatchError("A credit can't be negative.")
        if inc.status == "agreed" and credit != inc.credit_pence:
            raise BatchError("This credit is agreed. Reopen the incident to change it.")
        inc.credit_pence = credit
        entry.append(f"credit £{credit / 100:.2f}" if credit is not None else "credit cleared")
    if "status" in data and data["status"] != inc.status:
        if data["status"] not in INCIDENT_STATUSES:
            raise BatchError("No such status.")
        if data["status"] == "agreed" and inc.credit_pence is None:
            raise BatchError("Give the agreed credit first (£0 if none).")
        inc.status = data["status"]
        inc.agreed_at = local_now() if inc.status == "agreed" else None
        entry.append(inc.status)
    if str(data.get("note") or "").strip():
        entry.append(str(data["note"]).strip()[:1000])
    if entry:
        inc.log = list(inc.log or []) + [{"at": local_now().isoformat(timespec="minutes"), "by": by, "text": "; ".join(entry)}]
    db.commit()
    return inc


# What's late ---------------------------------------------------------------------------------------------------


def due(db: Session, today: date | None = None) -> dict:
    """For Today: batches due back today, and overdue ones (items still at the partner after the due date)."""
    today = today or local_now().date()
    sent = db.scalars(select(PartnerBatch).where(PartnerBatch.status == "sent", PartnerBatch.due_on <= today)
                      .order_by(PartnerBatch.due_on)).all()
    rows = [{"id": b.id, "ref": b.ref, "partner": b.partner.name, "due_on": b.due_on.isoformat(),
             "overdue": b.due_on < today, "outstanding": sum(1 for i in b.items if i.status == "at_partner")}
            for b in sent]
    open_incidents = db.scalar(select(func.count()).select_from(PartnerIncident).where(PartnerIncident.status == "open"))
    return {"due_today": [r for r in rows if not r["overdue"]], "overdue": [r for r in rows if r["overdue"]],
            "open_incidents": open_incidents}


def remind_overdue(db: Session, today: date | None = None) -> int:
    """Daily: tell the founder once about each batch that's past its due date with items still out."""
    from app.services import alerts, digest, shop
    today = today or local_now().date()
    sent = 0
    for r in due(db, today)["overdue"]:
        key = f"partner_overdue:{r['id']}:{r['due_on']}"
        if shop.setting(db, key):
            continue
        shop.set_setting(db, key, today.isoformat())
        db.commit()
        detail = f"{r['partner']}: batch {r['ref']} was due back {r['due_on']}; {r['outstanding']} item(s) still out."
        if not digest.note("Partners", f"Batch {r['ref']} overdue", detail):
            alerts.report(f"Partner batch {r['ref']} overdue", detail)
        sent += 1
    return sent


# The manifest: what the partner sees ----------------------------------------------------------------------------


def manifest(b: PartnerBatch) -> dict:
    """LAVE tags and care details only: no client names, addresses, contact details or order references."""
    def line(i: PartnerItem) -> dict:
        g = i.garment
        return {"tag": g.tag_code, "description": g.description, "service": g.service.title if g.service else "",
                "colour": g.colour, "fibre": g.fibre, "instructions": i.instructions, "rework": i.rework,
                "rework_note": _rework_note(i) if i.rework else ""}
    items = [i for i in b.items if i.status != "rejected"]
    return {"ref": b.ref, "partner": b.partner.name, "express": b.express, "notes": b.notes,
            "sent": b.sent_at.date().isoformat() if b.sent_at else None, "due_on": b.due_on.isoformat() if b.due_on else None,
            "count": len(items),
            "bags": [{"code": bag["code"], "seal": bag.get("seal", ""), "items": [line(i) for i in items if i.bag == bag["code"]]}
                     for bag in b.bags or []],
            "loose": [line(i) for i in items if not i.bag]}


def _rework_note(i: PartnerItem) -> str:
    from sqlalchemy.orm import object_session
    db = object_session(i)
    prev = db.scalar(select(PartnerItem).where(PartnerItem.garment_id == i.garment_id, PartnerItem.id < i.id,
                                               PartnerItem.status == "rework").order_by(PartnerItem.id.desc()).limit(1)) if db else None
    return prev.note if prev else ""


def manifest_text(m: dict) -> str:
    out = [f"LAVE manifest {m['ref']}", f"For: {m['partner']}", f"Sent: {m['sent'] or 'not yet'}",
           f"Due back: {m['due_on']}{' (EXPRESS)' if m['express'] else ''}", f"Items: {m['count']}", ""]
    if m["notes"]:
        out += [f"Notes: {m['notes']}", ""]

    def lines(items):
        for x in items:
            bits = [x["tag"], x["description"], x["service"], ", ".join(v for v in (x["colour"], x["fibre"]) if v)]
            out.append("  " + " | ".join(v for v in bits if v))
            if x["instructions"]:
                out.append(f"      Note: {x['instructions']}")
            if x["rework"]:
                out.append(f"      REWORK{': ' + x['rework_note'] if x['rework_note'] else ''}")
    for bag in m["bags"]:
        out.append(f"Bag {bag['code']}{' seal ' + bag['seal'] if bag['seal'] else ''} ({len(bag['items'])} items)")
        lines(bag["items"])
        out.append("")
    if m["loose"]:
        out.append(f"Loose items ({len(m['loose'])})")
        lines(m["loose"])
        out.append("")
    out.append("Please count on receipt and confirm the total to LAVE. Every item carries its LAVE tag: keep it attached.")
    return "\n".join(out)


def email_manifest(db: Session, b: PartnerBatch, by: str) -> str:
    """Email the manifest to the partner's first contact with an email address. Returns the address."""
    from app.services import mailer
    if b.status == "draft":
        raise BatchError("Send the batch first, so the manifest is final.")
    to = next((c.get("email") for c in b.partner.contacts or [] if c.get("email")), "")
    if not to:
        raise BatchError(f"{b.partner.name} has no contact email. Add one on the partner's profile.")
    m = manifest(b)
    mailer.send(to, f"LAVE manifest {b.ref}: {m['count']} items, due back {m['due_on']}", manifest_text(m), raise_errors=True)
    b.emailed_at = local_now()
    partners.note(db, b.partner, f"Manifest {b.ref} emailed to {to}.", by)
    db.commit()
    return to


# What Admin shows ----------------------------------------------------------------------------------------------


def _item(b: PartnerBatch, item_id: int) -> PartnerItem:
    item = next((i for i in b.items if i.id == item_id), None)
    if not item:
        raise BatchError("No such item in this batch.")
    return item


def _iso(v) -> str | None:
    return v.isoformat(timespec="minutes") if isinstance(v, datetime) else (v.isoformat() if v else None)


def describe(b: PartnerBatch, admin: bool, full: bool = False) -> dict:
    counts = {}
    for i in b.items:
        counts[i.status] = counts.get(i.status, 0) + 1
    today = local_now().date()
    out = {"id": b.id, "ref": b.ref, "partner_id": b.partner_id, "partner": b.partner.name, "status": b.status,
           "express": b.express, "due_on": _iso(b.due_on), "sent_at": _iso(b.sent_at), "back_at": _iso(b.back_at),
           "items": len(b.items), "counts": counts, "outstanding": counts.get("at_partner", 0),
           "overdue": b.status == "sent" and bool(b.due_on) and b.due_on < today and counts.get("at_partner", 0) > 0,
           "confirmed_count": b.confirmed_count,
           "mismatch": b.confirmed_count is not None and b.confirmed_count != len([i for i in b.items if i.status != "packed"])}
    if admin:
        out["cost_pence"] = sum(i.cost_pence or 0 for i in b.items)
    if not full:
        return out
    out |= {"notes": b.notes, "bags": b.bags or [], "sent_by": b.sent_by, "confirmed_at": _iso(b.confirmed_at),
            "emailed_at": _iso(b.emailed_at), "manifest": manifest(b),
            "contact_email": next((c.get("email") for c in b.partner.contacts or [] if c.get("email")), "")}
    out["lines"] = []
    for i in b.items:
        g = i.garment
        row = {"id": i.id, "tag": g.tag_code, "garment_id": g.id, "description": g.description,
               "service": g.service.title if g.service else "", "order_id": g.order_id, "order_ref": g.order.ref,
               "status": i.status, "status_label": ITEM_LABELS[i.status], "bag": i.bag, "instructions": i.instructions,
               "rework": i.rework, "charged": i.charged, "note": i.note, "back_at": _iso(i.back_at),
               "checked_at": _iso(i.checked_at)}
        if admin:
            row |= {"cost_pence": i.cost_pence, "cost_basis": i.cost_basis, "revenue_pence": i.revenue_pence,
                    "quote_pence": i.quote_pence}
        out["lines"].append(row)
    return out


def describe_incident(inc: PartnerIncident, admin: bool) -> dict:
    item = inc.item
    out = {"id": inc.id, "partner_id": inc.partner_id, "partner": inc.partner.name, "kind": inc.kind,
           "kind_label": INCIDENT_KINDS[inc.kind], "description": inc.description, "status": inc.status,
           "tag": item.garment.tag_code if item else None, "batch_ref": item.batch.ref if item else None,
           "batch_id": item.batch_id if item else None, "order_id": item.garment.order_id if item else None,
           "at": _iso(inc.created_at), "by": inc.by, "log": inc.log or []}
    if admin:
        out |= {"credit_pence": inc.credit_pence, "agreed_at": _iso(inc.agreed_at)}
    return out


def for_garment(db: Session, g: Garment) -> dict | None:
    """For the tag page (staff only): where the piece is with a partner, if it has been sent to one."""
    i = current(db, g)
    if not i:
        return None
    return {"partner": i.batch.partner.name, "partner_id": i.batch.partner_id, "batch_id": i.batch_id,
            "batch_ref": i.batch.ref, "status": i.status, "status_label": ITEM_LABELS[i.status],
            "due_on": _iso(i.batch.due_on), "item_id": i.id}


def eligible(db: Session, limit: int = 300) -> list[dict]:
    """Pieces that could go out now: inspected or in care, and not already with a partner."""
    busy = select(PartnerItem.garment_id).where(PartnerItem.status.in_(ACTIVE))
    rows = db.scalars(select(Garment).where(Garment.status.in_([ItemStatus.inspected, ItemStatus.in_care]),
                                            Garment.id.not_in(busy)).order_by(Garment.id).limit(limit)).all()
    out = []
    for g in rows:
        if g.order.status in BLOCKED_ORDERS:
            continue
        last = current(db, g)
        out.append({"tag": g.tag_code, "description": g.description, "order_ref": g.order.ref,
                    "service": g.service.title if g.service else "", "category": g.service.product_category if g.service else "",
                    "rework": bool(last and last.status == "rework"),
                    "rework_partner_id": last.batch.partner_id if last and last.status == "rework" else None})
    return out
