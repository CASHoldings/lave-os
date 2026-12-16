"""Members' usual collections: the same window on their zone's route day, booked ahead for them.

Agreed with Stanley, 15 Dec 2026:
- Essence is collected every other week; Elevate and Éclat every week (their extra collection a month is booked as
  usual). Each member has a fixed slot on their zone's route day.
- The van only stops if there's a bag: members confirm or skip by 6pm the day before. We ask the day before (from
  10am, by email, and by text when they have a mobile). No reply counts as yes, so a paying member is never missed.
- Each usual collection is a real booking made two weeks ahead, so it counts towards the day's 8 collections, and it
  comes with its return on the next route day, in the same window.
"""
from datetime import date, datetime, time, timedelta

import jwt
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (Address, Booking, BookingKind, BookingMode, BookingStatus, Client, MemberSlot, MembershipPlan,
                        OrderStatus, SlotTemplate)
from app.services.clock import local_now

AHEAD_DAYS = 14          # usual collections are booked this far ahead
ASK_FROM = time(10)      # "Bag ready?" goes out from 10am the day before
ANSWER_BY = time(18)     # ...and can be answered until 6pm the day before
TOKEN_TYP = "standing-answer"


def every_weeks(client: Client) -> int | None:
    """2 for Essence, 1 for Elevate and Éclat; None without an active membership."""
    m = client.membership
    if not m or not m.is_active:
        return None
    return 2 if m.plan == MembershipPlan.essence else 1


def answer_by(b: Booking) -> datetime:
    return datetime.combine(b.starts_at.date() - timedelta(days=1), ANSWER_BY)


# Setting it up

def set_slot(db: Session, client: Client, template_id: int, first_day: date, address_id: int) -> MemberSlot:
    """Choose (or change) the member's usual collection. Caller commits."""
    from app.services import area, routes
    weeks = every_weeks(client)
    if not weeks:
        raise HTTPException(403, "A usual collection comes with a LAVE membership.")
    t = db.get(SlotTemplate, template_id)
    if not t or not t.active or t.mode != BookingMode.lave_collects or t.weekday != first_day.weekday():
        raise HTTPException(400, "Choose a collection time from the calendar.")
    address = db.get(Address, address_id)
    if not address or address.client_id != client.id or address.archived:
        raise HTTPException(404, "Address not found.")
    if not area.in_zone(db, address.postcode):
        raise HTTPException(409, f"{address.postcode} is not yet in our area.")
    routes.check(db, address.postcode, t, first_day)
    slot = db.scalar(select(MemberSlot).where(MemberSlot.client_id == client.id))
    if slot:
        stop(db, slot, keep_row=True)
    else:
        slot = MemberSlot(client_id=client.id)
        db.add(slot)
    slot.template_id, slot.address_id, slot.first_day, slot.every_weeks, slot.active = template_id, address_id, first_day, weeks, True
    db.flush()
    book_ahead(db, slot)
    return slot


def stop(db: Session, slot: MemberSlot, keep_row: bool = False) -> int:
    """Stop a usual collection: cancel its future bookings that nobody has touched. Caller commits."""
    from app.services import orders as order_svc
    cancelled = 0
    for b in db.scalars(select(Booking).where(Booking.standing_slot_id == slot.id, Booking.status == BookingStatus.scheduled,
                                              Booking.starts_at > local_now())):
        _cancel(db, b, "Usual collection changed or stopped")
        cancelled += 1
    if not keep_row:
        slot.active = False
    db.flush()
    return cancelled


def _cancel(db: Session, b: Booking, note: str) -> None:
    from app.services import orders as order_svc
    b.status = BookingStatus.cancelled
    order = b.order
    if not order:
        return
    for leg in order.bookings:
        if leg.status == BookingStatus.scheduled:
            leg.status = BookingStatus.cancelled
    if order.status == OrderStatus.awaiting_collection:
        order_svc.advance(db, order, OrderStatus.cancelled, staff_id=None, note=note)


def occurrences(slot: MemberSlot, start: date, end: date) -> list[date]:
    days = []
    d = slot.first_day
    step = timedelta(weeks=slot.every_weeks)
    while d < start:
        d += step
    while d < end:
        days.append(d)
        d += step
    return days


def _return_slot(db: Session, slot: MemberSlot, collection: Booking) -> tuple[int, date] | None:
    """The return on the next route day, in the same window if it's free, otherwise the first free one that day."""
    from app.services import bookings, delivery
    from app.services.slots import available_slots
    ready = delivery.earliest_return(db, bookings.collected_by(db, collection), slot.address.postcode)
    found = [s for s in available_slots(db, ready.date(), 7, slot.template.window_type, BookingMode.lave_collects,
                                        not_before=ready, postcode=slot.address.postcode, zoned=True) if s.remaining > 0]
    if not found:
        return None
    first_day = found[0].day
    same = next((s for s in found if s.day == first_day and s.starts_at.time() == slot.template.start), None)
    pick = same or found[0]
    return pick.template_id, pick.day


def book_ahead(db: Session, slot: MemberSlot, today: date | None = None) -> list[Booking]:
    """Book this member's usual collections for the next two weeks, with their returns. Skipped and cancelled dates
    stay as they are. Caller commits."""
    from app.services import bookings, delivery, routes
    if not slot.active:
        return []
    client = slot.client
    weeks = every_weeks(client)
    if not weeks:
        return []
    slot.every_weeks = weeks  # follows a change of plan
    today = today or local_now().date()
    have = {b.starts_at.date() for b in db.scalars(select(Booking).where(Booking.standing_slot_id == slot.id))}
    closed = delivery.closed_days(db, today, today + timedelta(days=AHEAD_DAYS + 1))
    cfg = routes.config(db)
    zone = routes.zone_for(cfg, slot.address.postcode)
    made = []
    for day in occurrences(slot, today + timedelta(days=1), today + timedelta(days=AHEAD_DAYS + 1)):
        if day in have or day in closed or not routes.fits(cfg, zone, day, slot.template.start):
            continue
        try:
            with db.begin_nested():
                order = bookings.place(db, client, address=slot.address, collection=(slot.template_id, day),
                                       enforce_minimum=False, enforce_routes=False,
                                       client_notes="Usual collection")
                first = next(b for b in order.bookings if b.kind == BookingKind.collection)
                first.standing_slot_id = slot.id
                if back := _return_slot(db, slot, first):
                    bookings.book_return(db, order, back, slot.address, first_leg=first, enforce_routes=False)
                made.append(first)
        except HTTPException:
            continue  # that window is full that day: we'll call the member rather than double-book
    db.flush()
    return made


def run(db: Session, now: datetime | None = None) -> dict:
    """The background job: keep every usual collection booked two weeks ahead, and ask tomorrow's members if their bag
    is ready. Commits."""
    now = now or local_now()
    made = 0
    for slot in db.scalars(select(MemberSlot).where(MemberSlot.active.is_(True))).all():
        made += len(book_ahead(db, slot, now.date()))
    db.commit()
    asked = ask(db, now)
    return {"booked": made, "asked": asked}


# "Bag ready?"

def make_token(b: Booking) -> str:
    """Good until the collection day (checked on London time, so the link works the same in tests)."""
    return jwt.encode({"typ": TOKEN_TYP, "sub": str(b.id), "day": b.starts_at.date().isoformat()},
                      get_settings().secret_key, algorithm="HS256")


def link(b: Booking) -> str:
    return f"{get_settings().site_url}/usual-collection/{make_token(b)}/"


def booking_for(db: Session, token: str) -> Booking:
    try:
        claims = jwt.decode(token, get_settings().secret_key, algorithms=["HS256"], options={"require": ["sub"]})
    except jwt.PyJWTError:
        raise HTTPException(404, "This link isn't valid.")
    if local_now().date() > date.fromisoformat(str(claims.get("day", "2000-01-01"))):
        raise HTTPException(410, "This collection has passed.")
    b = db.get(Booking, int(claims["sub"])) if claims.get("typ") == TOKEN_TYP else None
    if not b or not b.standing_slot_id:
        raise HTTPException(404, "This link isn't valid.")
    return b


def answer(db: Session, b: Booking, reply: str, now: datetime | None = None) -> Booking:
    """yes: collect as planned. skip: cancel this collection and its return. By 6pm the day before. Caller commits."""
    from app.services import orders as order_svc
    now = now or local_now()
    if reply not in ("yes", "skip"):
        raise HTTPException(400, "Answer yes or skip.")
    if b.status == BookingStatus.cancelled and b.member_reply == "skip":
        if reply == "skip":
            return b
        raise HTTPException(409, "This collection was skipped. To have it after all, book a collection or call us.")
    if b.status != BookingStatus.scheduled:
        raise HTTPException(409, "This collection can no longer be changed.")
    if now > answer_by(b):
        raise HTTPException(409, "It's past 6pm the day before, so we're coming as planned. Call us if anything has "
                                 "changed.")
    b.member_reply = reply
    if reply == "skip":
        _cancel(db, b, "Skipped by the member")
    if b.order:
        order_svc.log(db, b.order, "member_reply", "Bag ready: we'll collect as planned" if reply == "yes"
                      else "Skipped this collection", visible=False)
    db.flush()
    return b


def ask(db: Session, now: datetime | None = None) -> int:
    """From 10am, ask members with a usual collection tomorrow: "Bag ready? Yes / Skip". Once each. Commits."""
    from app.services import notices
    now = now or local_now()
    if now.time() < ASK_FROM:
        return 0
    tomorrow = datetime.combine(now.date() + timedelta(days=1), time())
    due = db.scalars(select(Booking).where(
        Booking.standing_slot_id.is_not(None), Booking.status == BookingStatus.scheduled,
        Booking.standing_asked_at.is_(None), Booking.starts_at >= tomorrow,
        Booking.starts_at < tomorrow + timedelta(days=1))).all()
    sent = 0
    for b in due:
        b.standing_asked_at = now
        db.commit()
        if b.member_reply:
            continue
        notices.standing_ask(b, link(b))
        sent += 1
    return sent


def describe(db: Session, client: Client) -> dict | None:
    """For the member's account: their usual collection and the next ones."""
    from app.services import routes
    slot = db.scalar(select(MemberSlot).where(MemberSlot.client_id == client.id, MemberSlot.active.is_(True)))
    if not slot:
        return None
    t = slot.template
    upcoming = db.scalars(select(Booking).where(Booking.standing_slot_id == slot.id, Booking.starts_at > local_now())
                          .order_by(Booking.starts_at)).all()
    return {"template_id": t.id, "weekday": t.weekday, "start": t.start.strftime("%H:%M"), "end": t.end.strftime("%H:%M"),
            "window_type": t.window_type.value, "every_weeks": slot.every_weeks, "address_id": slot.address_id,
            "first_day": slot.first_day.isoformat(), "zone": routes.for_postcode(db, slot.address.postcode),
            "next": [{"booking_id": b.id, "day": b.starts_at.date().isoformat(), "status": b.status.value,
                      "reply": b.member_reply, "answer_by": answer_by(b).isoformat()} for b in upcoming[:4]]}
