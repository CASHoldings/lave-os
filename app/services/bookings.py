"""Placing bookings: a home collection or an atelier drop-off, the return, and returns booked later.

The rules themselves live in delivery.py (charges, turnaround), area.py (service area) and ateliers.py (drop-off
locations); this module applies them in one place for the website and for staff.
"""
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import (Address, Booking, BookingKind, BookingMode, BookingStatus, Client, Order, OrderStatus, SlotTemplate,
                        WindowType, AtelierLocation)
from app.services import area, ateliers, delivery, routes
from app.services.slots import reserve_slot


def _in_zone(db: Session, address: Address | None, purpose: str) -> Address:
    if not address:
        raise HTTPException(400, f"Choose the address where we should {purpose} your items.")
    if not area.in_zone(db, address.postcode):
        raise HTTPException(409, f"{address.postcode} is not yet in our area, so we can't {purpose} there. "
                                 "Choose an address in SW11, Nine Elms or Battersea Power Station.")
    return address


def _home_template(db: Session, template_id: int) -> SlotTemplate:
    t = db.get(SlotTemplate, template_id)
    if not t or t.mode != BookingMode.lave_collects:
        raise HTTPException(400, "Choose a collection or return time from the calendar.")
    return t


def collected_by(db: Session, first_leg: Booking) -> datetime:
    """When the 48 hours start: the end of the collection window, or when a drop-off counts as collected."""
    if first_leg.atelier_id:
        return delivery.deemed_collection(db, first_leg.checked_in_at or first_leg.starts_at)
    return first_leg.ends_at


# Drop-off clients collect their items from the atelier: no home return, so no van stop and no charge
# (Stanley, 15 Dec 2026).
DROPOFF_COLLECT = "Drop-off orders are collected from the atelier once they're ready, so there's no return to book."


def place(db: Session, client: Client, *, address: Address | None, collection: tuple[int, date] | None = None,
          dropoff: tuple[int, date, int] | None = None, delivery_slot: tuple[int, date] | None = None,
          requested_items: list | None = None, estimate_pence: int | None = None, return_preference: str = "",
          enforce_minimum: bool = True, enforce_routes: bool = True, leave_at_concierge: bool = False,
          **order_fields) -> Order:
    """Create the order with its collection (or drop-off) and, if chosen, its return. Caller commits."""
    if bool(collection) == bool(dropoff):
        raise HTTPException(400, "Choose a collection time, or an atelier and day to drop off.")
    from app.services import repository as repo
    mode = "dropoff" if dropoff else "home"
    minimum, short = repo.booked_minimum(db, requested_items or [], mode)
    if short and enforce_minimum:  # staff booking by phone may go under; the minimum still applies at review
        raise HTTPException(409, repo.short_text(db, short, mode))
    level = delivery.member_level(client)
    longer = delivery.longer_items(db, requested_items or [])
    if not longer:
        return_preference = ""
    elif return_preference not in ("together", "split"):
        return_preference = "together"
    if dropoff and delivery_slot:
        raise HTTPException(409, DROPOFF_COLLECT)
    if delivery_slot and return_preference == "together":
        raise HTTPException(409, delivery.LONGER_NOTE + " Choose a split return to book the rest now, or we'll arrange "
                                 "one return when everything is ready.")

    order = Order(client_id=client.id, requested_items=requested_items or [], estimate_pence=estimate_pence,
                  return_preference=return_preference, minimum_pence=minimum,
                  delivery_basis={"level": level, "value_pence": estimate_pence or 0}, **order_fields)
    db.add(order)
    db.flush()

    if collection:
        t = _home_template(db, collection[0])
        _in_zone(db, address, "collect")
        if enforce_routes:  # staff booking by phone may pick any day
            routes.check(db, address.postcode, t, collection[1])
            if routes.config(db)["enabled"]:
                quiet = routes.check_day_open(db, collection[1], address.postcode)["surcharge_pence"]
                if quiet:  # a quiet, still-provisional day (Admin: Zones & route days)
                    order.delivery_basis = {**order.delivery_basis, "quiet_pence": quiet}
        first = reserve_slot(db, template_id=collection[0], day=collection[1], client_id=client.id,
                             kind=BookingKind.collection, address_id=address.id, order_id=order.id)
    else:
        atelier_id, day, bags = dropoff
        cfg = delivery.config(db)
        loc = db.get(AtelierLocation, atelier_id)
        if not cfg["dropoff_enabled"] or (loc and loc.members_only and not level):
            raise HTTPException(403, "Atelier drop-off is for LAVE members. Book a home collection instead.")
        loc = ateliers.check_open(db, loc, day)
        opens, closes = ateliers.hours_on(loc, day)
        first = Booking(client_id=client.id, order_id=order.id, kind=BookingKind.collection, mode=BookingMode.drop_off,
                        window_type=WindowType.saver, atelier_id=loc.id, bags=max(1, min(bags, 20)),
                        starts_at=datetime.combine(day, opens), ends_at=datetime.combine(day, closes), fee_pence=0)
        db.add(first)
        db.flush()

    if delivery_slot:
        book_return(db, order, delivery_slot, address, first_leg=first, enforce_routes=enforce_routes)
    db.refresh(order)
    if leave_at_concierge and address and routes.building_for(routes.config(db), address.postcode):
        for b in order.bookings:  # a partner building resident: we collect from, and return to, the concierge desk
            b.leave_at_concierge = True
    delivery.recompute(db, order)
    return order


def book_return(db: Session, order: Order, slot: tuple[int, date], address: Address | None,
                first_leg: Booking | None = None, enforce_routes: bool = True) -> Booking:
    """Book a return (delivery) for an order: 48 hours or more after collection, to an address in the area.
    The order keeps a single collection & delivery charge. Caller commits."""
    if order.status in (OrderStatus.delivered, OrderStatus.cancelled):
        raise HTTPException(409, "This order has no return to book.")
    first_leg = first_leg or next((b for b in order.bookings if b.kind == BookingKind.collection), None)
    if not first_leg:
        raise HTTPException(409, "This order has no collection yet.")
    if first_leg.atelier_id:
        raise HTTPException(409, DROPOFF_COLLECT)
    t = _home_template(db, slot[0])
    _in_zone(db, address, "deliver")
    if enforce_routes:
        routes.check(db, address.postcode, t, slot[1])
    not_before = delivery.earliest_return(db, collected_by(db, first_leg), address.postcode)
    if datetime.combine(slot[1], t.start) < not_before:
        raise HTTPException(409, f"Your items are ready from {when_text(not_before)}. Choose a return from then.")
    b = reserve_slot(db, template_id=slot[0], day=slot[1], client_id=order.client_id, kind=BookingKind.delivery,
                     address_id=address.id, order_id=order.id, not_before=not_before)
    db.flush()
    db.refresh(order)
    delivery.recompute(db, order)
    return b


def move_after(db: Session, b: Booking) -> datetime | None:
    """The earliest a return can move to: 48 hours after its collection. None for a collection."""
    if b.kind != BookingKind.delivery or not b.order:
        return None
    first = next((x for x in b.order.bookings if x.kind == BookingKind.collection and x.status != BookingStatus.cancelled), None)
    return delivery.earliest_return(db, collected_by(db, first), b.address.postcode if b.address else None) if first else None


def move(db: Session, b: Booking, slot: tuple[int, date], by: str = "client") -> Booking:
    """Move a home collection or return to another time in the same kind of window (Saver or one-hour), so the charge
    doesn't change. A collection can't move so late that a booked return would come back too soon. Caller commits."""
    from app.config import get_settings
    from app.services.clock import local_now
    if b.status not in (BookingStatus.scheduled, BookingStatus.missed):
        raise HTTPException(409, "This visit can no longer be moved.")
    missed = b.status == BookingStatus.missed
    if b.atelier_id or b.mode != BookingMode.lave_collects:
        raise HTTPException(409, "To change a drop-off, simply reply to your confirmation email and we'll help.")
    if by == "client" and not missed and local_now() > b.starts_at - timedelta(minutes=get_settings().cancel_cutoff_minutes):
        raise HTTPException(409, "It's too close to the visit to change it online. Call us and we'll help.")
    t = _home_template(db, slot[0])
    if t.window_type != b.window_type:
        raise HTTPException(409, "Choose a time in the same kind of window. To change between Saver and one-hour, "
                                 "call us and we'll help.")
    if by == "client":
        routes.check(db, b.address.postcode if b.address else None, t, slot[1])
        if b.kind == BookingKind.collection and routes.config(db)["enabled"]:
            routes.check_day_open(db, slot[1], b.address.postcode if b.address else None)
    not_before = move_after(db, b)
    if not_before and datetime.combine(slot[1], t.start) < not_before:
        raise HTTPException(409, f"Your items are ready from {when_text(not_before)}. Choose a return from then.")
    # Check the new time has room by reserving it, then move this visit there (keeping its reference).
    fresh = reserve_slot(db, template_id=slot[0], day=slot[1], client_id=b.client_id, kind=b.kind,
                         address_id=b.address_id, order_id=None, not_before=not_before)
    if b.kind == BookingKind.collection and b.order:
        ready = delivery.earliest_return(db, fresh.ends_at, b.address.postcode if b.address else None)
        clash = [r for r in b.order.bookings if r.kind == BookingKind.delivery and r.status == BookingStatus.scheduled
                 and r.starts_at < ready]
        if clash:
            db.delete(fresh)
            db.flush()
            raise HTTPException(409, f"Your return is booked for {when_text(clash[0].starts_at)}, which would be too "
                                     f"soon after this collection. Move your return to {when_text(ready)} or later first.")
    before = b.starts_at
    b.template_id, b.starts_at, b.ends_at = fresh.template_id, fresh.starts_at, fresh.ends_at
    b.reminded_at = b.on_the_way_sent_at = None
    if missed:
        b.status = BookingStatus.scheduled  # rebooked (its missed-visit record and any charge stay)
    db.delete(fresh)
    db.flush()
    if b.order:
        from app.services import orders as order_svc
        what = "Collection" if b.kind == BookingKind.collection else "Return"
        change = f"rebooked for {when_text(b.starts_at)}" if missed else f"moved from {when_text(before)} to {when_text(b.starts_at)}"
        order_svc.log(db, b.order, "moved", f"{what} {change}" + ("" if by == "client" else f" (by {by})"))
    return b


MISSED_WINDOW_DAYS = 365  # one free missed visit per customer in any 12 months


def missed_recently(db: Session, client_id: int, now: datetime | None = None) -> int:
    """How many visits this customer has missed in the last 12 months."""
    from sqlalchemy import select
    from app.services.clock import local_now
    since = (now or local_now()) - timedelta(days=MISSED_WINDOW_DAYS)
    logs = db.scalars(select(Booking.missed_log).where(Booking.client_id == client_id, Booking.missed_log.is_not(None))).all()
    return sum(1 for log in logs for m in (log or []) if datetime.fromisoformat(m["at"]) >= since)


def record_missed(db: Session, b: Booking, staff_id: int | None = None) -> int:
    """We couldn't complete a home visit (nobody in, or a late cancellation by phone). A customer's first missed visit
    in any 12 months is rebooked free; each one after that is charged (Terms, 10): the collection & delivery charge
    for that window, or a flat charge for members. Returns the charge added. Caller commits."""
    from app.services.clock import local_now
    order = b.order
    if not order or b.atelier_id or b.mode != BookingMode.lave_collects:
        return 0
    fee = delivery.missed_visit_charge(db, order, b) if missed_recently(db, b.client_id) else 0
    b.missed_log = [*(b.missed_log or []), {"at": local_now().isoformat(timespec="seconds"), "fee_pence": fee}]
    from app.services import orders as order_svc
    what = "collection" if b.kind == BookingKind.collection else "return"
    order_svc.log(db, order, "missed_visit",
                  f"We couldn't complete your {what} ({when_text(b.starts_at)}). "
                  + (f"A {delivery.pounds(fee)} missed visit charge applies." if fee
                     else "Your first missed visit in 12 months is rebooked free."), staff_id)
    return fee


def undo_missed(db: Session, b: Booking, staff_id: int | None = None) -> None:
    """A visit marked missed by mistake: take back the last record (and its charge). Caller commits."""
    if not b.missed_log:
        return
    last = b.missed_log[-1]
    b.missed_log = b.missed_log[:-1]
    if b.order:
        from app.services import orders as order_svc
        order_svc.log(db, b.order, "missed_visit_undone",
                      "Missed visit taken back" + (f": {delivery.pounds(last['fee_pence'])} charge removed" if last.get("fee_pence") else ""),
                      staff_id, visible=False)


def when_text(t: datetime) -> str:
    """Wednesday 28 October, 7am"""
    h = t.hour % 12 or 12
    clock = (f"{h}" if not t.minute else f"{h}:{t.minute:02d}") + ("am" if t.hour < 12 else "pm")
    return f"{t:%A} {t.day} {t:%B}, {clock}"


def ready_from_text(t: datetime) -> str:
    return f"Your items are ready from {when_text(t)}. Choose any time from then."


def ready_after(db: Session, collected: datetime, postcode: str | None = None) -> dict:
    """{"earliest_return", "text"} for a collection: the next route day in the customer's zone, or 48 hours on."""
    nxt = routes.next_route_start(db, postcode, collected) if postcode else None
    ready = nxt or delivery.earliest_return(db, collected)
    text = (f"Back on your next route day: {when_text(ready)} or later." if nxt else ready_from_text(ready))
    return {"earliest_return": ready.isoformat(), "text": text}
