"""Daily route suggestions for Admin (Stanley, 15 Dec 2026: suggest only, for now; nothing here moves a booking).

- Thin days: a provisional route day close to its cut-off without enough collections, with the day its customers
  could be offered instead so one day runs full; and days that missed their cut-off but still have bookings.
- Returns at risk: bags reach the partner's evening drop-off on the collection day (handover time), and come back
  after the partner's turnaround (48 hours for every partner today). A return booked to start before then would
  miss its route day: the line names the route day it can really make.
"""
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Booking, BookingKind, BookingMode, BookingStatus
from app.services import routes
from app.services.clock import local_now

LOOK_AHEAD = 8      # days of route days to look at
SOON = timedelta(hours=48)  # a thin day is worth a line once its cut-off is this close


def _day(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b}"


def _when(t: datetime) -> str:
    h = t.hour % 12 or 12
    return f"{_day(t.date())} {h}{'' if not t.minute else f':{t.minute:02d}'}{'am' if t.hour < 12 else 'pm'}"


def thin_days(db: Session, today: date | None = None) -> list[dict]:
    cfg = routes.config(db)
    if not cfg["enabled"]:
        return []
    now = local_now()
    today = today or now.date()
    route_days = set(routes.days_for(cfg, None))
    board = {d: x for d, x in routes.day_board(db, today, today + timedelta(days=LOOK_AHEAD + 4), cfg).items()
             if d.weekday() in route_days}
    out = []
    for d, x in sorted(board.items()):
        if d > today + timedelta(days=LOOK_AHEAD) or x["status"] == "confirmed" or not x["orders"] and x["status"] == "short":
            continue
        n, need = x["orders"], cfg["min_orders"]
        others = [(e, y) for e, y in board.items() if e != d and e > today and y["open"] and abs((e - d).days) <= 4]
        best = max(others, key=lambda ey: (ey[1]["orders"], -abs((ey[0] - d).days)), default=None)
        if x["status"] == "short":
            text = f"{_day(d)} missed its cut-off with {n} collection{'' if n == 1 else 's'} booked. Run it anyway"
            text += f", or offer {'that customer' if n == 1 else 'them'} {_day(best[0])} ({best[1]['orders']} booked)." if best else "."
        else:
            by = datetime.fromisoformat(x["confirm_by"])
            if by - now > SOON:
                continue
            text = f"{_day(d)}: {n} of {need} collections, cut-off {_when(by)}."
            if best and n and best[1]["orders"] + n >= need:
                text += f" Offer {'that customer' if n == 1 else f'these {n} customers'} {_day(best[0])} ({best[1]['orders']} booked) so one day runs full."
            elif n:
                text += " Run it anyway, or let it close and offer its customers another day."
            else:
                text += " Nothing booked yet: it will close at the cut-off."
        out.append({"day": d.isoformat(), "kind": "thin_day", "text": text, "href": "#/settings?tab=routes"})
    return out


def partner_back(cfg: dict, collected: date) -> datetime:
    return datetime.combine(collected, routes._t(cfg["handover_time"])) + timedelta(hours=cfg["partner_hours"])


def first_route_day_after(db: Session, postcode: str | None, t: datetime) -> datetime | None:
    """The first start of the zone's block at or after t."""
    nxt = routes.next_route_start(db, postcode, t - timedelta(days=1))
    while nxt and nxt < t:
        nxt = routes.next_route_start(db, postcode, nxt)
    return nxt


def returns_at_risk(db: Session, today: date | None = None) -> list[dict]:
    cfg = routes.config(db)
    if not cfg["enabled"]:
        return []
    today = today or local_now().date()
    rows = db.scalars(select(Booking).where(
        Booking.kind == BookingKind.delivery, Booking.mode == BookingMode.lave_collects, Booking.atelier_id.is_(None),
        Booking.status == BookingStatus.scheduled, Booking.order_id.is_not(None),
        Booking.starts_at >= datetime.combine(today, datetime.min.time())).order_by(Booking.starts_at)).all()
    out = []
    for r in rows:
        coll = next((b for b in r.order.bookings if b.kind == BookingKind.collection
                     and b.status in (BookingStatus.scheduled, BookingStatus.en_route, BookingStatus.completed)), None)
        if not coll:
            continue
        back = partner_back(cfg, coll.starts_at.date())
        if back <= r.starts_at:
            continue
        pc = r.address.postcode if r.address else None
        can = first_route_day_after(db, pc, back)
        text = (f"{r.order.ref}: return booked {_when(r.starts_at)}, but the partner has the bags until {_when(back)} "
                f"({cfg['partner_hours']}h from the evening hand-off).")
        text += f" Next route day it can make: {_day(can.date())}." if can else ""
        out.append({"booking_id": r.id, "order_id": r.order_id, "kind": "return_at_risk", "text": text,
                    "back": back.isoformat(), "can_make": can.isoformat() if can else None,
                    "href": f"#/orders/{r.order_id}"})
    return out


def suggestions(db: Session, today: date | None = None) -> list[dict]:
    return thin_days(db, today) + returns_at_risk(db, today)
