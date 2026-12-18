"""What the LAVE concierge can look up, and the actions it can offer (Stanley, 14 December 2026).

Every tool reads through the same services the website and /api/me use, so the concierge follows the rules LAVE OS
already enforces. Tools that read a client's own orders, bookings or Vault only work for a signed-in client, and only
ever see that client's records.

The concierge never changes anything itself. A tool that would change something (cancel or move a visit, start a
booking) returns an *action*: a button the chat shows the client, which calls the existing endpoint only when they
press it. So nothing happens without the client's own tap, and the existing checks (2 hours' notice, capacity, card
payment) still apply.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable
from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (Booking, BookingMode, BookingStatus, Client, Order, PageContent, VaultItem, VaultStatus,
                        WindowType)
from app.services.clock import local_now


class ToolError(Exception):
    """A problem to tell the model about (shown to it as an error result, never to the client as-is)."""


@dataclass
class Context:
    db: Session
    client: Client | None
    actions: list[dict] = field(default_factory=list)  # buttons to show under the reply

    def need_client(self) -> Client:
        if not self.client:
            raise ToolError("The visitor isn't signed in. Ask them to sign in at /account/login/ to see their own "
                            "orders, visits and Vault.")
        return self.client


def _pounds(pence: int | None) -> str | None:
    return None if pence is None else f"£{pence / 100:,.2f}"


def _when(t: datetime) -> str:
    return t.strftime("%A %-d %B, %H:%M")


# Public: anyone on the website

def check_postcode(ctx: Context, postcode: str) -> dict:
    from app.services import area
    pc = area.normalise(postcode)
    ok = area.in_zone(ctx.db, pc)
    return {"postcode": pc, "in_area": ok, "message": "" if ok else area.OUT_OF_AREA,
            "waitlist_page": None if ok else "/book/"}


def search_prices(ctx: Context, query: str) -> dict:
    from app.services import repository as repo
    needle = query.strip().lower()
    if not needle:
        raise ToolError("Give a word to search for, such as 'shirt' or 'duvet'.")
    rows = repo.search(ctx.db, needle)
    if not rows and needle.endswith("s"):
        rows = repo.search(ctx.db, needle[:-1])
    out = []
    for s in rows[:12]:
        priced_later = s.sale_mode in repo.PRICED_LATER
        out.append({"item": s.name, "category": s.product_category, "service": s.service_type,
                    "price": None if priced_later else _pounds(s.price_pence),
                    "how_sold": repo.SALE_LABELS.get(s.sale_mode, s.sale_mode),
                    "priced_at_the_atelier": priced_later, "page": f"/atelier/prices/#{s.slug}" if s.slug else "/atelier/prices/"})
    return {"query": query, "results": out, "full_price_list": "/atelier/prices/"}


def delivery_terms(ctx: Context) -> dict:
    from app.services import delivery
    t = delivery.public_terms(ctx.db)
    s = get_settings()
    return {**t, "turnaround_hours": t["turnaround"], "notice_hours": s.booking_min_notice_minutes / 60,
            "booking_horizon_days": s.booking_horizon_days,
            "cancel_free_until_hours_before": s.cancel_cutoff_minutes / 60,
            "notes": [f"A home collection needs items worth {t['home_minimum']} or more.",
                      f"Collection and return are one charge: {t['saver']} in a 3-hour Saver window, {t['hour']} in a one-hour window.",
                      f"Members always get Saver free; one-hour is {t['essence_hour']} for Essence and included for Elevate and Éclat.",
                      f"Members dropping off at a LAVE atelier need {t['dropoff_minimum']}, with no collection or delivery charge.",
                      "Returns are at least 24 hours after collection."]}


def membership_plans(ctx: Context) -> dict:
    from app.site import store
    plans = store.load(ctx.db).plans
    return {"plans": [{"name": p["name"], "tagline": p.get("tagline", ""), "monthly": _pounds(p.get("price_pence")),
                       "annual": _pounds(p.get("annual_pence")) if p.get("annual_pence") else None,
                       "includes": p.get("headline", [])} for p in plans],
            "page": "/memberships/"}


def available_slots(ctx: Context, start_day: str | None = None, days: int = 3, window: str = "saver") -> dict:
    from app.services.slots import available_slots as find
    today = local_now().date()
    try:
        start = date.fromisoformat(start_day) if start_day else today
    except ValueError:
        raise ToolError("start_day must be a date like 2026-12-18.")
    start = max(start, today)
    try:
        wt = WindowType(window)
    except ValueError:
        raise ToolError("window must be 'hour' or 'saver'.")
    days = max(1, min(int(days or 3), 7))
    slots = [s for s in find(ctx.db, start, days, wt, BookingMode.lave_collects) if s.remaining > 0]
    return {"window": wt.value, "fee_note": "1-hour windows have a fee; Saver windows are wider and cheaper.",
            "slots": [{"day": s.day.isoformat(), "from": s.starts_at.strftime("%H:%M"), "to": s.ends_at.strftime("%H:%M"),
                       "label": f"{s.starts_at:%a %-d %b}, {s.starts_at:%H:%M}–{s.ends_at:%H:%M}",
                       "template_id": s.template_id} for s in slots[:24]],
            "more": len(slots) > 24}


POLICIES = {"terms": "/policies/terms/", "cancellation": "/policies/cancellation/",
            "garment-care": "/policies/garment-care/", "privacy": "/policies/privacy/"}


def read_policy(ctx: Context, name: str) -> dict:
    path = POLICIES.get(name)
    if not path:
        raise ToolError(f"Policies are: {', '.join(POLICIES)}.")
    page = ctx.db.scalar(select(PageContent).where(PageContent.path == path))
    if not page:
        raise ToolError("That policy isn't available right now.")
    return {"title": page.title, "page": path, "text": page.body[:12000]}


def upcoming_events(ctx: Context) -> dict:
    from app.services import content
    events = content.upcoming_events(ctx.db)[:8]
    return {"events": [{"title": e.title, "when": content.event_when(e.event_starts_at, e.event_ends_at),
                        "page": f"/laveworld/events/{e.slug}/"} for e in events],
            "page": "/laveworld/experiences/"}


def start_booking(ctx: Context, postcode: str = "", note: str = "") -> dict:
    """Offer a button to the booking page (the booking itself, address and payment happen there)."""
    query = urlencode({"postcode": postcode.strip()[:12]}) if postcode.strip() else ""
    href = "/book/" + (f"?{query}" if query else "")
    ctx.actions.append({"type": "link", "label": "Book a collection", "href": href})
    return {"offered": True, "button": "Book a collection", "href": href,
            "tell_the_visitor": "They choose the time, address and pay on the booking page."}


# Signed in: the client's own things

def _booking_line(db: Session, b: Booking) -> dict:
    from app.services import bookings as bookings_svc
    s = get_settings()
    cutoff = b.starts_at - timedelta(minutes=s.cancel_cutoff_minutes)
    can_change = (b.status == BookingStatus.scheduled and local_now() <= cutoff)
    return {"booking_id": b.id, "ref": b.ref, "kind": b.kind.value, "when": _when(b.starts_at),
            "until": b.ends_at.strftime("%H:%M"), "status": b.status.value, "order_ref": b.order.ref if b.order else None,
            "at_atelier": bool(b.atelier_id), "can_cancel_or_move_online": can_change and b.mode == BookingMode.lave_collects}


def my_visits(ctx: Context) -> dict:
    client = ctx.need_client()
    now = local_now()
    rows = ctx.db.scalars(select(Booking).where(Booking.client_id == client.id, Booking.ends_at >= now,
                                                Booking.status.in_([BookingStatus.scheduled, BookingStatus.en_route]))
                          .order_by(Booking.starts_at)).all()
    return {"visits": [_booking_line(ctx.db, b) for b in rows]}


def my_orders(ctx: Context) -> dict:
    from app.serializers import CLIENT_LABELS
    client = ctx.need_client()
    rows = ctx.db.scalars(select(Order).where(Order.client_id == client.id).order_by(Order.created_at.desc()).limit(10))
    return {"orders": [{"ref": o.ref, "status": CLIENT_LABELS[o.status.value], "pieces": len(o.items),
                        "total": _pounds(o.total_pence), "balance": _pounds(o.balance_pence),
                        "booked_on": o.created_at.strftime("%-d %B %Y")} for o in rows],
            "page": "/account/orders/"}


def order_status(ctx: Context, ref: str) -> dict:
    from app.serializers import CLIENT_LABELS
    from app.services import tracking
    client = ctx.need_client()
    o = ctx.db.scalar(select(Order).where(Order.ref == ref.strip().upper(), Order.client_id == client.id))
    if not o:
        raise ToolError("No order with that reference on this account. my_orders lists them.")
    return {"ref": o.ref, "status": CLIENT_LABELS[o.status.value],
            "pieces": [{"tag": g.tag_code, "piece": g.description, "stage": tracking.LABELS.get(g.status, g.status.value),
                        "service": g.service.name if g.service else None, "price": _pounds(g.price_pence)} for g in o.items],
            "visits": [_booking_line(ctx.db, b) for b in o.bookings],
            "total": _pounds(o.total_pence), "paid": _pounds(o.paid_pence), "balance": _pounds(o.balance_pence),
            "recent_updates": [{"what": CLIENT_LABELS.get(e.status, e.status.replace("_", " ").capitalize()),
                                "note": e.note, "at": _when(e.at)} for e in o.events if e.visible_to_client][-6:],
            "page": f"/account/orders/{o.ref}/"}


def my_vault(ctx: Context) -> dict:
    client = ctx.need_client()
    rows = ctx.db.scalars(select(VaultItem).where(VaultItem.client_id == client.id,
                                                  VaultItem.status != VaultStatus.returned)).all()
    return {"pieces": [{"tag": v.tag_code, "piece": v.description, "season": v.season, "status": v.status.value}
                       for v in rows], "page": "/account/vault/"}


def _own_booking(ctx: Context, booking_id: int) -> Booking:
    client = ctx.need_client()
    b = ctx.db.get(Booking, int(booking_id))
    if not b or b.client_id != client.id:
        raise ToolError("No visit with that id on this account. my_visits lists them.")
    line = _booking_line(ctx.db, b)
    if not line["can_cancel_or_move_online"]:
        raise ToolError("This visit can't be changed online (too close to the window, already under way, or at an "
                        "atelier). The atelier can help: +44 7763 566 145, hello@lavelondon.com.")
    return b


def offer_cancel_visit(ctx: Context, booking_id: int, reason: str = "") -> dict:
    b = _own_booking(ctx, booking_id)
    whole = b.kind.value == "collection" and b.order and b.order.status.value == "awaiting_collection"
    ctx.actions.append({"type": "confirm", "label": f"Cancel {b.kind.value} on {_when(b.starts_at)}",
                        "method": "POST", "url": f"/api/me/bookings/{b.id}/cancel",
                        "body": {"reason": reason[:300] or "Cancelled through the concierge"},
                        "done": "Cancelled. You'll have an email to confirm it."})
    return {"offered": True, "note": "The visitor confirms with the button; nothing is cancelled until they do.",
            "cancels_whole_order": bool(whole)}


def offer_move_visit(ctx: Context, booking_id: int, day: str, template_id: int) -> dict:
    from app.services.slots import available_slots as find
    b = _own_booking(ctx, booking_id)
    try:
        d = date.fromisoformat(day)
    except ValueError:
        raise ToolError("day must be a date like 2026-12-18.")
    match = next((s for s in find(ctx.db, d, 1, b.window_type, b.mode) if s.template_id == int(template_id)), None)
    if not match or match.remaining <= 0:
        raise ToolError(f"That time isn't free. Use available_slots with window='{b.window_type.value}'.")
    ctx.actions.append({"type": "confirm", "label": f"Move to {_when(match.starts_at)}",
                        "method": "POST", "url": f"/api/me/bookings/{b.id}/move",
                        "body": {"template_id": match.template_id, "day": d.isoformat()},
                        "done": "Moved. You'll have an email with the new time."})
    return {"offered": True, "new_time": _when(match.starts_at),
            "note": "The visitor confirms with the button; nothing moves until they do."}


# The list the model sees. Order and wording are fixed, so the prompt cache holds.

def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


TOOLS: list[tuple[Callable[..., dict], str, dict]] = [
    (check_postcode, "Check whether LAVE collects from and delivers to a UK postcode.",
     _schema({"postcode": {"type": "string"}}, ["postcode"])),
    (search_prices, "Search the Atelier price list by garment or textile (e.g. 'shirt', 'wedding dress', 'duvet'). "
                    "Use before quoting any price.",
     _schema({"query": {"type": "string"}}, ["query"])),
    (delivery_terms, "Collection and return charges, turnaround, notice and cancellation rules.", _schema({})),
    (membership_plans, "LAVE membership plans with prices and what each includes.", _schema({})),
    (available_slots, "Free home collection windows. window is 'saver' (wider, cheaper) or 'hour' (1-hour, paid).",
     _schema({"start_day": {"type": "string", "description": "YYYY-MM-DD; today if left out"},
              "days": {"type": "integer", "description": "1 to 7"},
              "window": {"type": "string", "enum": ["saver", "hour"]}})),
    (read_policy, "Read one of LAVE's policies in full before answering questions about it.",
     _schema({"name": {"type": "string", "enum": list(POLICIES)}}, ["name"])),
    (upcoming_events, "LAVE Experiences and events coming up.", _schema({})),
    (start_booking, "Show the visitor a 'Book a collection' button. Use when they want to book.",
     _schema({"postcode": {"type": "string"}, "note": {"type": "string"}})),
    (my_visits, "Signed-in client: their upcoming collections and returns, with booking ids.", _schema({})),
    (my_orders, "Signed-in client: their recent orders.", _schema({})),
    (order_status, "Signed-in client: where an order and each piece in it is, and what's owed.",
     _schema({"ref": {"type": "string"}}, ["ref"])),
    (my_vault, "Signed-in client: pieces stored in their Vault.", _schema({})),
    (offer_cancel_visit, "Signed-in client: show a button that cancels one of their visits when they press it.",
     _schema({"booking_id": {"type": "integer"}, "reason": {"type": "string"}}, ["booking_id"])),
    (offer_move_visit, "Signed-in client: show a button that moves a visit to a free window (from available_slots, "
                       "same window type) when they press it.",
     _schema({"booking_id": {"type": "integer"}, "day": {"type": "string"}, "template_id": {"type": "integer"}},
             ["booking_id", "day", "template_id"])),
]

BY_NAME = {fn.__name__: fn for fn, _, _ in TOOLS}


def definitions() -> list[dict]:
    return [{"name": fn.__name__, "description": desc, "input_schema": schema, "strict": True}
            for fn, desc, schema in TOOLS]


def run(ctx: Context, name: str, args: dict[str, Any]) -> tuple[dict | str, bool]:
    """Run one tool: (result, is_error)."""
    fn = BY_NAME.get(name)
    if not fn:
        return f"Unknown tool {name}.", True
    try:
        return fn(ctx, **(args or {})), False
    except ToolError as e:
        return str(e), True
    except TypeError:
        return "Those arguments don't fit this tool.", True
