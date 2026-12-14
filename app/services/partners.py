"""Outsourcing partners (Admin → Partners): profiles, onboarding, rate cards and what an item costs LAVE.

Phase 1 of docs: "LAVE Partners" spec. Partners never touch LAVE clients: everything they are given carries LAVE
tags only. Commercial terms and rates are for admins; other staff see the operational profile.
"""
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Partner, PartnerDocument, PartnerLog, PartnerRate, PartnerRole, PartnerStatus, Service
from app.services.clock import local_now

# The onboarding checklist: the open items in each partner schedule (OPS-012A/B), ticked off in Admin.
CHECKLIST = [
    ("entity", "Legal or trading entity confirmed"),
    ("location", "Processing location confirmed"),
    ("rates", "Rates agreed (percentage or rate card)"),
    ("payment", "VAT and payment terms agreed"),
    ("sla", "Cut-off and turnaround agreed"),
    ("capacity", "Capacity and blackout process agreed"),
    ("custody", "Custody, tags and bag process agreed"),
    ("rework", "Rework and incident process agreed"),
    ("insurance", "Insurance evidence received"),
    ("test", "Controlled test passed"),
    ("activation", "Backup activation test passed"),  # secondary partners only
    ("approval", "Founder approval recorded"),
]
LABELS = dict(CHECKLIST)
EXPIRY_WARNING = timedelta(days=30)

PROFILE = ["name", "legal_entity", "company_number", "address", "other_sites", "contacts", "accepts", "refuses",
           "cutoff", "turnaround_days", "express_days", "service_notes", "capacity_week", "capacity_peak", "notes"]
COMMERCIAL = ["percent_bp", "vat_registered", "invoice_cycle", "payment_terms_days", "express_surcharge", "rework_terms",
              "commercial_notes", "liability_cap_pence", "insurance", "insurance_expires", "agreement_expires"]
INTS = {"turnaround_days", "express_days", "capacity_week", "capacity_peak", "percent_bp", "payment_terms_days",
        "liability_cap_pence"}
DATES = {"insurance_expires", "agreement_expires"}


class PartnerError(ValueError):
    pass


def steps(p: Partner) -> list[str]:
    """The checklist steps that apply: the activation test only for a secondary (continuity) partner."""
    return [k for k, _ in CHECKLIST if k != "activation" or p.role == PartnerRole.secondary]


def outstanding(p: Partner) -> list[str]:
    done = p.checklist or {}
    return [k for k in steps(p) if not done.get(k)]


def note(db: Session, p: Partner, text: str, by: str = "") -> None:
    p.log.insert(0, PartnerLog(text=text[:4000], by=by[:120], at=local_now()))


def _clean(field: str, value):
    if field in INTS:
        if value in (None, ""):
            return None
        n = int(value)
        if n < 0:
            raise PartnerError("Numbers can't be negative.")
        if field == "percent_bp" and n > 10000:
            raise PartnerError("The percentage can't be more than 100%.")
        return n
    if field in DATES:
        return date.fromisoformat(value) if value else None
    if field == "vat_registered":
        return bool(value)
    if field == "invoice_cycle":
        if value not in ("weekly", "monthly"):
            raise PartnerError("Invoice cycle is weekly or monthly.")
        return value
    if field == "contacts":
        rows = value if isinstance(value, list) else []
        return [{k: str(c.get(k) or "").strip()[:160] for k in ("name", "role", "phone", "email")}
                for c in rows if isinstance(c, dict) and any(str(c.get(k) or "").strip() for k in ("name", "phone", "email"))]
    if field == "accepts":
        items = value if isinstance(value, list) else str(value or "").split(",")
        return [s.strip()[:80] for s in items if str(s).strip()]
    return str(value or "").strip()


def create(db: Session, data: dict, by: str) -> Partner:
    name = str(data.get("name") or "").strip()
    if not name:
        raise PartnerError("Give the partner a name.")
    p = Partner(name=name[:160], role=PartnerRole(data.get("role") or "secondary"))
    db.add(p)
    db.flush()
    update(db, p, data, by, admin=True, log=False)
    note(db, p, f"Partner added as {p.role.value}.", by)
    db.commit()
    return p


def update(db: Session, p: Partner, data: dict, by: str, admin: bool, log: bool = True) -> Partner:
    allowed = PROFILE + (COMMERCIAL + ["role"] if admin else [])
    changed = []
    try:
        for field in allowed:
            if field not in data:
                continue
            value = PartnerRole(data[field]) if field == "role" else _clean(field, data[field])
            if field == "name" and not value:
                raise PartnerError("Give the partner a name.")
            if getattr(p, field) != value:
                setattr(p, field, value)
                changed.append(field)
    except (TypeError, ValueError) as e:
        raise PartnerError(str(e) if isinstance(e, PartnerError) else "Check the numbers and dates.") from e
    if log and changed:
        note(db, p, "Updated: " + ", ".join(f.replace("_", " ") for f in changed) + ".", by)
    db.commit()
    return p


def tick(db: Session, p: Partner, step: str, done: bool, by: str) -> Partner:
    if step not in steps(p):
        raise PartnerError("No such onboarding step.")
    checklist = dict(p.checklist or {})
    if done:
        checklist[step] = local_now().date().isoformat()
    else:
        checklist.pop(step, None)
    p.checklist = checklist
    note(db, p, f"{'Done' if done else 'Reopened'}: {LABELS[step]}.", by)
    db.commit()
    return p


def set_status(db: Session, p: Partner, status: str, by: str) -> Partner:
    try:
        new = PartnerStatus(status)
    except ValueError as e:
        raise PartnerError("No such status.") from e
    if new == PartnerStatus.approved and outstanding(p):
        left = ", ".join(LABELS[k].lower() for k in outstanding(p))
        raise PartnerError(f"Finish onboarding before approving. Still to do: {left}.")
    if new != p.status:
        note(db, p, f"Status: {p.status.value} → {new.value}.", by)
        p.status = new
        db.commit()
    return p


def can_receive(p: Partner) -> bool:
    """Only an approved partner may be sent LAVE items (phase 2 checks this when a batch is built)."""
    return p.status == PartnerStatus.approved


# Rate card and the hybrid pricing rule -------------------------------------------------------------------------


def add_rate(db: Session, p: Partner, service_id: int | None, category: str, price_pence: int, by: str) -> PartnerRate:
    category = (category or "").strip()[:80]
    if price_pence is None or price_pence < 0:
        raise PartnerError("Give a price of £0 or more.")
    service = db.get(Service, service_id) if service_id else None
    if service_id and not service:
        raise PartnerError("That service isn't on the price list.")
    if not service and not category:
        raise PartnerError("Choose a service or a category.")
    for r in p.rates:  # one rate per service, and per category
        if (service and r.service_id == service.id) or (not service and not r.service_id and r.category.lower() == category.lower()):
            r.price_pence = price_pence
            note(db, p, f"Rate changed: {_rate_label(r)} {price_pence / 100:.2f}.", by)
            db.commit()
            return r
    r = PartnerRate(service_id=service.id if service else None, category="" if service else category,
                    price_pence=price_pence)
    p.rates.append(r)
    db.flush()
    db.refresh(r)
    note(db, p, f"Rate added: {_rate_label(r)} £{price_pence / 100:.2f}.", by)
    db.commit()
    return r


def remove_rate(db: Session, p: Partner, rate_id: int, by: str) -> None:
    r = next((r for r in p.rates if r.id == rate_id), None)
    if not r:
        raise PartnerError("No such rate.")
    note(db, p, f"Rate removed: {_rate_label(r)}.", by)
    p.rates.remove(r)
    db.commit()


def _rate_label(r: PartnerRate) -> str:
    return r.service.title if r.service else f"all {r.category}"


def cost(p: Partner, service: Service | None, revenue_pence: int | None, quote_pence: int | None = None) -> dict:
    """What one item costs LAVE at this partner, and why. In order: an agreed quote; the rate card entry for the
    service; the rate for its category; the partner's percentage of the item's Net Eligible Service Revenue (for a
    member's item, its price-list price). None when nothing applies yet."""
    if quote_pence is not None:
        return {"pence": quote_pence, "basis": "quote", "detail": "Agreed quote"}
    if service:
        for r in p.rates:
            if r.service_id == service.id:
                return {"pence": r.price_pence, "basis": "service_rate", "detail": f"Rate card: {service.title}"}
        category = (service.product_category or "").lower()
        for r in p.rates:
            if not r.service_id and category and r.category.lower() == category:
                return {"pence": r.price_pence, "basis": "category_rate", "detail": f"Rate card: all {r.category}"}
    base = revenue_pence if revenue_pence is not None else (service.price_pence if service else None)
    if p.percent_bp is not None and base is not None:
        return {"pence": round(base * p.percent_bp / 10000), "basis": "percent",
                "detail": f"{p.percent_bp / 100:g}% of £{base / 100:.2f}"}
    return {"pence": None, "basis": "none", "detail": "No rate agreed yet"}


# Documents and log ---------------------------------------------------------------------------------------------


def add_document(db: Session, p: Partner, title: str, url: str, expires_on: str | None, by: str) -> PartnerDocument:
    title = (title or "").strip()[:200]
    url = (url or "").strip()[:600]
    if not title:
        raise PartnerError("Give the document a title.")
    if url and not url.startswith(("https://", "http://")):
        raise PartnerError("The link should start with https://.")
    try:
        expires = date.fromisoformat(expires_on) if expires_on else None
    except ValueError as e:
        raise PartnerError("Check the expiry date.") from e
    d = PartnerDocument(title=title, url=url, expires_on=expires)
    p.documents.append(d)
    note(db, p, f"Document added: {title}.", by)
    db.commit()
    return d


def remove_document(db: Session, p: Partner, doc_id: int, by: str) -> None:
    d = next((d for d in p.documents if d.id == doc_id), None)
    if not d:
        raise PartnerError("No such document.")
    note(db, p, f"Document removed: {d.title}.", by)
    p.documents.remove(d)
    db.commit()


def expiring(db: Session, today: date | None = None) -> list[dict]:
    """Insurance, agreements and documents of active partners that expire within 30 days (or already have)."""
    today = today or local_now().date()
    soon = today + EXPIRY_WARNING
    out = []
    for p in db.scalars(select(Partner).where(Partner.status != PartnerStatus.ended)).all():
        dated = [("Insurance", p.insurance_expires), ("Agreement", p.agreement_expires),
                 *[(d.title, d.expires_on) for d in p.documents]]
        for what, when in dated:
            if when and when <= soon:
                out.append({"partner_id": p.id, "partner": p.name, "what": what, "expires": when.isoformat(),
                            "expired": when < today})
    return sorted(out, key=lambda e: e["expires"])


def remind_expiring(db: Session, today: date | None = None) -> int:
    """Daily: tell the founder once about each thing expiring within 30 days (in the morning email)."""
    from app.services import alerts, digest, shop
    today = today or local_now().date()
    sent = 0
    for e in expiring(db, today):
        key = f"partner_expiry:{e['partner_id']}:{e['what']}:{e['expires']}"
        if shop.setting(db, key):
            continue
        shop.set_setting(db, key, today.isoformat())
        db.commit()
        when = "expired on" if e["expired"] else "expires on"
        title = f"{e['partner']}: {e['what']} {when} {e['expires']}"
        if not digest.note("Partners", title, "Update it in Admin → Partners."):
            alerts.report(f"Partner {e['what'].lower()} {when} {e['expires']}", title + ". Update it in Admin → Partners.")
        sent += 1
    return sent


# What Admin shows ----------------------------------------------------------------------------------------------


def describe(p: Partner, admin: bool, full: bool = False) -> dict:
    done = p.checklist or {}
    out = {"id": p.id, "name": p.name, "role": p.role.value, "status": p.status.value, "accepts": p.accepts or [],
           "turnaround_days": p.turnaround_days, "can_receive": can_receive(p),
           "onboarding": {"done": len(steps(p)) - len(outstanding(p)), "of": len(steps(p))},
           "contact": (p.contacts or [{}])[0].get("name", "") if p.contacts else ""}
    if admin:
        out["percent_bp"] = p.percent_bp
        out["rates"] = len(p.rates)
    if not full:
        return out
    out |= {f: getattr(p, f) for f in PROFILE}
    out["checklist"] = [{"key": k, "label": LABELS[k], "done": done.get(k)} for k in steps(p)]
    out["documents"] = [{"id": d.id, "title": d.title, "url": d.url,
                         "expires_on": d.expires_on.isoformat() if d.expires_on else None} for d in p.documents]
    out["log"] = [{"at": l.at.isoformat(timespec="minutes") if l.at else None, "by": l.by, "text": l.text} for l in p.log[:50]]
    if admin:
        for f in COMMERCIAL:
            v = getattr(p, f)
            out[f] = v.isoformat() if isinstance(v, date) else v
        out["rate_card"] = [{"id": r.id, "service_id": r.service_id, "label": _rate_label(r),
                             "kind": "service" if r.service_id else "category", "price_pence": r.price_pence,
                             "list_price_pence": r.service.price_pence if r.service else None} for r in p.rates]
    return out
