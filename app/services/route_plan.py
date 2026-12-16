"""The run for a route day, planned the evening before (Stanley, 15 Dec 2026):

- Stops go zone by zone in the order the van visits (A in the morning, C at midday, B in the evening), then by window;
  Admin can move any stop up or down.
- Each stop gets an estimated arrival: the van starts each zone at the start of its hours, spends `minutes_per_stop`
  at each door (counting the items included), and never arrives before a window opens.
- The evening before, each customer is told a one-hour arrival window inside the window they booked: "Your driver will
  arrive between 5 and 6pm". Admin can send them early; otherwise they go out automatically at 7pm.
- On the day, when a stop is marked done or missed, the customer two stops further on is told "your driver is two
  stops away".
"""
from datetime import date, datetime, time, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import Booking, BookingKind, BookingMode, BookingStatus
from app.services import routes
from app.services.clock import local_now

NEAR = 2  # "your driver is two stops away"


def _block_start(cfg: dict, b: Booking) -> time:
    zone = routes.zone_for(cfg, b.address.postcode if b.address else None)
    return routes._t(zone["start"]) if zone else b.starts_at.time()


def stops(db: Session, day: date) -> list[Booking]:
    """The day's home visits (collections and returns) in run order."""
    cfg = routes.config(db)
    start = datetime.combine(day, time())
    rows = db.scalars(select(Booking).where(
        Booking.starts_at >= start, Booking.starts_at < start + timedelta(days=1), Booking.mode == BookingMode.lave_collects,
        Booking.atelier_id.is_(None), Booking.status.in_([BookingStatus.scheduled, BookingStatus.en_route,
                                                          BookingStatus.completed, BookingStatus.missed]))).all()
    return sorted(rows, key=lambda b: (b.route_order if b.route_order is not None else 10_000, _block_start(cfg, b),
                                       b.starts_at, b.id))


def _floor(t: datetime, minutes: int = 30) -> datetime:
    return t.replace(minute=t.minute - t.minute % minutes, second=0, microsecond=0)


def plan(db: Session, day: date) -> list[Booking]:
    """Number the stops and work out each one's one-hour arrival window. Caller commits."""
    cfg = routes.config(db)
    per_stop = timedelta(minutes=cfg["minutes_per_stop"])
    run = stops(db, day)
    cursor = None
    last_block = None
    for i, b in enumerate(run):
        b.route_order = i
        block = datetime.combine(day, _block_start(cfg, b))
        if last_block != block:  # a new zone: the van starts it at the start of its hours, or as soon as it gets there
            cursor = max(cursor or block, block)
            last_block = block
        if b.eta_sent_at and b.eta_from:  # the customer has been told: their hour stands
            cursor = max(cursor, b.eta_from) + per_stop
            continue
        arrive = max(cursor, b.starts_at)
        cursor = arrive + per_stop
        frm = _floor(arrive)
        to = frm + timedelta(hours=1)
        if to > b.ends_at:  # keep the hour inside the window they booked
            to, frm = b.ends_at, max(b.starts_at, b.ends_at - timedelta(hours=1))
        b.eta_from, b.eta_to = frm, to
    db.flush()
    return run


def move(db: Session, booking: Booking, by: int) -> list[Booking]:
    """Move a stop up (-1) or down (+1) the run, then plan again. Caller commits."""
    run = stops(db, booking.starts_at.date())
    i = next(n for n, b in enumerate(run) if b.id == booking.id)
    j = max(0, min(len(run) - 1, i + by))
    run.insert(j, run.pop(i))
    for n, b in enumerate(run):
        b.route_order = n
    db.flush()
    return plan(db, booking.starts_at.date())


def hour_text(frm: datetime, to: datetime) -> str:
    def h(t: datetime) -> str:
        hh = t.hour % 12 or 12
        return (f"{hh}" if not t.minute else f"{hh}:{t.minute:02d}") + ("am" if t.hour < 12 else "pm")
    return f"between {h(frm)} and {h(to)}"


def send_arrival_times(db: Session, day: date) -> int:
    """Plan the day, then tell each customer their one-hour arrival window, once. Returns how many were told. Commits."""
    from app.services import notices
    run = plan(db, day)
    db.commit()
    sent = 0
    for b in run:
        if b.status != BookingStatus.scheduled or b.eta_sent_at or not b.eta_from:
            continue
        claimed = db.execute(update(Booking).where(Booking.id == b.id, Booking.eta_sent_at.is_(None))
                             .values(eta_sent_at=local_now())).rowcount
        db.commit()
        if claimed == 1:
            notices.arrival_window(b, hour_text(b.eta_from, b.eta_to))
            sent += 1
    return sent


def evening(db: Session, now: datetime | None = None) -> int:
    """The background job: from the set time (7pm), send tomorrow's arrival windows if Admin hasn't already."""
    now = now or local_now()
    cfg = routes.config(db)
    if not cfg["enabled"] or now.time() < routes._t(cfg["send_eta_at"]):
        return 0
    day = now.date() + timedelta(days=1)
    start = datetime.combine(day, time())
    waiting = db.scalar(select(Booking.id).where(
        Booking.starts_at >= start, Booking.starts_at < start + timedelta(days=1), Booking.mode == BookingMode.lave_collects,
        Booking.atelier_id.is_(None), Booking.status == BookingStatus.scheduled, Booking.eta_sent_at.is_(None)).limit(1))
    return send_arrival_times(db, day) if waiting else 0


def after_stop(db: Session, b: Booking) -> Booking | None:
    """A stop was done or missed: tell the customer two stops further on that the driver is close. Commits."""
    from app.services import notices
    run = [x for x in stops(db, b.starts_at.date())]
    ids = [x.id for x in run]
    if b.id not in ids:
        return None
    later = [x for x in run[ids.index(b.id) + 1:] if x.status == BookingStatus.scheduled]
    if len(later) < NEAR:
        target = later[-1] if later else None
    else:
        target = later[NEAR - 1]
    if not target or target.near_sent_at:
        return None
    claimed = db.execute(update(Booking).where(Booking.id == target.id, Booking.near_sent_at.is_(None))
                         .values(near_sent_at=local_now())).rowcount
    db.commit()
    if claimed == 1:
        notices.driver_near(target)
        return target
    return None


def describe(db: Session, day: date) -> list[dict]:
    """For Admin: the run with each stop's zone, window and arrival hour."""
    cfg = routes.config(db)
    out = []
    for b in stops(db, day):
        zone = routes.zone_for(cfg, b.address.postcode if b.address else None)
        out.append({"id": b.id, "order": b.route_order, "kind": b.kind.value, "zone": zone["code"] if zone else "",
                    "client": b.client.first_name + " " + (b.client.last_name or ""),
                    "address": b.address.line1 + ", " + b.address.postcode if b.address else "",
                    "starts_at": b.starts_at.isoformat(), "ends_at": b.ends_at.isoformat(), "status": b.status.value,
                    "usual": bool(b.standing_slot_id), "member_reply": b.member_reply,
                    "eta_from": b.eta_from.isoformat() if b.eta_from else None,
                    "eta_to": b.eta_to.isoformat() if b.eta_to else None,
                    "eta_sent": bool(b.eta_sent_at), "near_sent": bool(b.near_sent_at)})
    return out
