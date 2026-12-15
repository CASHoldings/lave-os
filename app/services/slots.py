import secrets
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    Booking,
    BookingKind,
    BookingMode,
    BookingStatus,
    SlotHold,
    SlotTemplate,
    WindowType,
)
from app.services.clock import local_now


@dataclass
class Slot:
    template_id: int
    day: date
    starts_at: datetime
    ends_at: datetime
    window_type: WindowType
    mode: BookingMode
    fee_pence: int
    remaining: int

    @property
    def key(self) -> str:
        return f"{self.template_id}@{self.day.isoformat()}"


HOLD_MINUTES = 30  # default; Admin → Settings → Collection & delivery sets it (delivery.config "hold_minutes")
HOLD_COOKIE = "lave_hold"
# The visitor's own hold, set per request from their cookie: their held places don't count against them.
OWN_HOLD: ContextVar[str | None] = ContextVar("own_hold", default=None)


def _booked_counts(db: Session, start: datetime, end: datetime) -> dict[tuple[int, datetime], int]:
    counts = _booking_counts(db, start, end)
    q = (select(SlotHold.template_id, SlotHold.starts_at, func.count())
         .where(SlotHold.starts_at >= start, SlotHold.starts_at < end, SlotHold.expires_at > local_now()))
    if OWN_HOLD.get():
        q = q.where(SlotHold.token != OWN_HOLD.get())
    for tid, at, n in db.execute(q.group_by(SlotHold.template_id, SlotHold.starts_at)).all():
        counts[(tid, at)] = counts.get((tid, at), 0) + n
    return counts


def _booking_counts(db: Session, start: datetime, end: datetime) -> dict[tuple[int, datetime], int]:
    rows = db.execute(
        select(Booking.template_id, Booking.starts_at, func.count())
        .where(
            Booking.starts_at >= start,
            Booking.starts_at < end,
            Booking.status != BookingStatus.cancelled,
            Booking.template_id.is_not(None),
        )
        .group_by(Booking.template_id, Booking.starts_at)
    ).all()
    return {(tid, at): n for tid, at, n in rows}


def available_slots(
    db: Session,
    start_day: date,
    days: int,
    window_type: WindowType,
    mode: BookingMode,
    not_before: datetime | None = None,
    postcode: str | None = None,
    zoned: bool = False,
) -> list[Slot]:
    """Slots in [start_day, start_day + days) that a client may still book.

    `not_before` lets the delivery picker hide slots earlier than the chosen collection. `zoned` keeps a home
    customer to their route days and their zone's hours (routes.py); with no postcode yet, any route day.
    """
    settings = get_settings()
    now = local_now()
    earliest = now + timedelta(minutes=settings.booking_min_notice_minutes)
    if not_before and not_before > earliest:
        earliest = not_before
    horizon = now.date() + timedelta(days=settings.booking_horizon_days)

    templates = db.scalars(
        select(SlotTemplate).where(
            SlotTemplate.active.is_(True),
            SlotTemplate.window_type == window_type,
            SlotTemplate.mode == mode,
        ).order_by(SlotTemplate.start)
    ).all()
    by_weekday: dict[int, list[SlotTemplate]] = {}
    for t in templates:
        by_weekday.setdefault(t.weekday, []).append(t)

    end_day = start_day + timedelta(days=days)
    from app.services.delivery import closed_days
    blackouts = closed_days(db, start_day, end_day)  # bank holidays and days the founder has closed
    booked = _booked_counts(db, datetime.combine(start_day, datetime.min.time()), datetime.combine(end_day, datetime.min.time()))

    from app.services import routes
    route_cfg = routes.config(db) if zoned and mode == BookingMode.lave_collects else None
    zone = routes.zone_for(route_cfg, postcode) if route_cfg else None

    slots: list[Slot] = []
    for offset in range(days):
        day = start_day + timedelta(days=offset)
        if day in blackouts or day > horizon:
            continue
        for t in by_weekday.get(day.weekday(), []):
            starts = datetime.combine(day, t.start)
            if starts < earliest:
                continue
            if route_cfg and not routes.fits(route_cfg, zone, day, t.start):
                continue
            if route_cfg and route_cfg["enabled"] and zone and zone.get("building") and not routes.building_open(zone, starts):
                continue
            remaining = t.capacity - booked.get((t.id, starts), 0)
            slots.append(Slot(t.id, day, starts, datetime.combine(day, t.end), t.window_type, t.mode, t.fee_pence, max(0, remaining)))
    return slots


def reserve_slot(
    db: Session,
    *,
    template_id: int,
    day: date,
    client_id: int,
    kind: BookingKind,
    address_id: int | None,
    order_id: int | None = None,
    not_before: datetime | None = None,
    notes: str = "",
) -> Booking:
    """Create a booking if the slot is valid and has room. Caller commits."""
    # Lock the template row so two clients can't take the last place at once (Postgres; SQLite serialises writes).
    template = db.scalar(select(SlotTemplate).where(SlotTemplate.id == template_id).with_for_update())
    if not template or not template.active or template.weekday != day.weekday():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That time slot isn't offered on this day.")

    match = next(
        (s for s in available_slots(db, day, 1, template.window_type, template.mode, not_before) if s.template_id == template_id),
        None,
    )
    if not match:
        raise HTTPException(status.HTTP_409_CONFLICT, "That slot is no longer available. Pick another time.")
    if match.remaining <= 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "That slot has just been fully booked. Pick another time.")
    if template.mode == BookingMode.lave_collects and not address_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose the address we should visit.")

    booking = Booking(
        client_id=client_id,
        order_id=order_id,
        template_id=template.id,
        kind=kind,
        mode=template.mode,
        window_type=template.window_type,
        address_id=address_id if template.mode == BookingMode.lave_collects else None,
        starts_at=match.starts_at,
        ends_at=match.ends_at,
        fee_pence=template.fee_pence,
        notes=notes,
    )
    db.add(booking)
    db.flush()
    return booking


# Holding a slot for an hour while the customer shops

def current_hold(db: Session, token: str | None) -> list[SlotHold]:
    if not token:
        return []
    return list(db.scalars(select(SlotHold).where(SlotHold.token == token, SlotHold.expires_at > local_now())
                           .order_by(SlotHold.starts_at)))


def hold(db: Session, token: str | None, collection: tuple[int, date], delivery: tuple[int, date] | None) -> tuple[str, list[SlotHold]]:
    """Keep these slots for HOLD_MINUTES, replacing any earlier hold by the same visitor. Caller commits."""
    token = token or secrets.token_urlsafe(24)
    release(db, token)
    OWN_HOLD.set(token)
    from app.services.delivery import config
    expires = local_now() + timedelta(minutes=config(db)["hold_minutes"])
    rows = []
    not_before = None
    for leg, pick in (("collection", collection), ("delivery", delivery)):
        if not pick:
            continue
        template = db.get(SlotTemplate, pick[0])
        if not template or not template.active or template.weekday != pick[1].weekday():
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "That time slot isn't offered on this day.")
        match = next((s for s in available_slots(db, pick[1], 1, template.window_type, template.mode, not_before)
                      if s.template_id == template.id), None)
        if not match or match.remaining <= 0:
            raise HTTPException(status.HTTP_409_CONFLICT, "That slot has just been taken. Pick another time.")
        rows.append(SlotHold(token=token, leg=leg, template_id=template.id, starts_at=match.starts_at,
                             ends_at=match.ends_at, expires_at=expires))
        not_before = match.ends_at
    db.add_all(rows)
    db.flush()
    return token, rows


def extend(db: Session, token: str | None) -> list[SlotHold]:
    """"Need more time?": add the extra minutes to a hold that's close to running out. Caller commits."""
    from app.services.delivery import config
    rows = current_hold(db, token)
    if not rows:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Your reserved time has run out. Please choose a time again.")
    extra = timedelta(minutes=config(db)["hold_extra_minutes"])
    if min(h.expires_at for h in rows) - local_now() > extra:
        raise HTTPException(status.HTTP_409_CONFLICT, "You can add more time once there's less than "
                                                      f"{int(extra.total_seconds() // 60)} minutes left.")
    for h in rows:
        h.expires_at = h.expires_at + extra
    db.flush()
    return rows


def release(db: Session, token: str | None) -> None:
    if token:
        db.query(SlotHold).filter(SlotHold.token == token).delete()
    db.query(SlotHold).filter(SlotHold.expires_at < local_now() - timedelta(days=1)).delete()  # tidy old ones
