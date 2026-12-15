"""Zones and route days: which days and times the van visits each part of the area.

Plan agreed with Stanley on 15 Dec 2026 (launch route and collection plan):
- Route days run 48 hours apart: Tuesday, Thursday and Saturday at launch. Only route days can be booked, so a quiet
  day never appears.
- The area is split into zones on postcode sectors. At launch one van covers every zone on each route day, in time
  blocks: A (Nine Elms & Battersea Park, concierge buildings) in the morning, C (West Battersea) at midday, B (Between
  the Commons) late afternoon and evening, when people are home. Customers only see their own zone's windows.
- Returns go on the next route day ("Back on your next route day, usually 48 hours").
- Once a zone regularly passes about 16 orders a day it gets its own day pair: give it its own days here.

Provisional days (agreed 15 Dec 2026): a route day only runs with 8 or more booked collections. Until it has them it's
"provisional", and customers see that when they book. It must reach them by the cut-off (6pm two days before);
after that, an unconfirmed day isn't offered for new collections (Admin can still run it anyway). Busy days show
"Popular", and a quiet day can carry a small surcharge (off unless set).

A window belongs to a zone when it starts inside the zone's block. Everything is editable in Admin → Settings → Zones
& route days, without a deploy. With zones off, every slot template is bookable as before.
"""
import json
import re
from collections import Counter
from datetime import date, datetime, time, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ServicePostcode, ServiceSector, SiteSetting, SlotTemplate

KEY = "routes.config"
SECTOR = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]? \d$")
POSTCODE = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]? \d[A-Z]{2}$")
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

DEFAULTS = {
    "enabled": False,       # switched on for the live site by migration 0011 (tests and fresh installs start off)
    "days": [1, 3, 5],      # Tuesday, Thursday, Saturday (0 = Monday)
    "min_orders": 8,            # collections a route day needs to run
    "confirm_days_before": 2,   # ...by this many days before
    "confirm_time": "18:00",    # ...at this time
    "popular_at": 12,           # "Popular" from this many collections
    "quiet_below": 4,           # a quiet day has fewer than this many
    "quiet_surcharge_pence": 0, # extra charge for a collection on a quiet, still-provisional day (0: off)
    "run_anyway": [],           # ISO dates Admin has confirmed whatever the count
    "minutes_per_stop": 20,     # the evening-before plan: time at each door, counting included, plus the drive
    "send_eta_at": "19:00",     # arrival windows go out by this time the evening before, if not sent already
    "partner_hours": 48,        # partner turnaround from the evening hand-off (all partners 48h; asked for ~32h)
    "handover_time": "22:00",   # bags reach the partner's evening drop-off point by this time on the collection day
    # Partner buildings (concierge): fixed visits, usually two a week 48 hours apart, booked by a cut-off. A building
    # is found by its full postcode, and its visits replace the zone's route days for everyone living there.
    "buildings": [],
    "zones": [
        {"code": "A", "name": "Nine Elms & Battersea Park",
         "area": "Battersea Power Station, Embassy Gardens, Queenstown and the riverside towers",
         "sectors": ["SW11 4", "SW11 7", "SW11 8", "SW11 9", "SW8 3", "SW8 4", "SW8 5"],
         "start": "07:00", "end": "12:00", "days": []},
        {"code": "C", "name": "West Battersea",
         "area": "Falcon Road, Battersea Square and the riverside towards Wandsworth Bridge",
         "sectors": ["SW11 2", "SW11 3"],
         "start": "12:00", "end": "16:00", "days": []},
        {"code": "B", "name": "Between the Commons",
         "area": "Northcote Road, Clapham Junction, Lavender Hill and the Wandsworth Common side",
         "sectors": ["SW11 1", "SW11 5", "SW11 6"],
         "start": "16:00", "end": "22:00", "days": []},
    ],
}


# Settings

def config(db: Session) -> dict:
    row = db.get(SiteSetting, KEY)
    saved = json.loads(row.value) if row and row.value else {}
    cfg = {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}
    cfg["days"] = sorted({int(d) for d in cfg["days"]})
    for k in ("min_orders", "confirm_days_before", "popular_at", "quiet_below", "quiet_surcharge_pence", "minutes_per_stop",
              "partner_hours"):
        cfg[k] = int(cfg[k])
    cfg["zones"] = [{**{"area": "", "days": []}, **z} for z in cfg["zones"]]
    cfg["buildings"] = [{**BUILDING_DEFAULTS, **b} for b in cfg["buildings"]]
    return cfg


BUILDING_DEFAULTS = {"name": "", "slug": "", "address": "", "postcodes": [], "days": [], "start": "10:00", "end": "12:00",
                     "cutoff_hours": 24, "concierge": "", "concierge_phone": "", "active": True}


def _norm_postcode(raw: str) -> str:
    s = "".join(str(raw).upper().split())
    return f"{s[:-3]} {s[-3:]}" if len(s) > 3 else s


def _clean_building(b: dict) -> dict:
    name = str(b.get("name", "")).strip()[:80]
    if not name:
        raise HTTPException(400, "Every partner building needs a name.")
    slug = re.sub(r"[^a-z0-9]+", "-", (str(b.get("slug") or "").strip() or name).lower()).strip("-")[:60]
    start, end = str(b.get("start", "")).strip(), str(b.get("end", "")).strip()
    if not TIME.match(start) or not TIME.match(end) or start >= end:
        raise HTTPException(400, f"{name}: give the visit as two times, such as 10:00 and 12:00.")
    postcodes = []
    for raw in b.get("postcodes", []):
        pc = _norm_postcode(raw)
        if not pc:
            continue
        if not POSTCODE.match(pc):
            raise HTTPException(400, f"{name}: {raw} isn't a full postcode. Write it like SW11 7BZ.")
        if pc not in postcodes:
            postcodes.append(pc)
    if not postcodes:
        raise HTTPException(400, f"{name}: add the building's postcode, so residents are recognised.")
    days = sorted({int(d) for d in b.get("days", []) if 0 <= int(d) <= 5})
    if not days:
        raise HTTPException(400, f"{name}: choose its visit days (two a week, 48 hours apart, such as Tuesday and Thursday).")
    return {"name": name, "slug": slug, "address": str(b.get("address", "")).strip()[:200], "postcodes": postcodes,
            "days": days, "start": start, "end": end, "cutoff_hours": max(0, int(b.get("cutoff_hours", 24))),
            "concierge": str(b.get("concierge", "")).strip()[:80], "concierge_phone": str(b.get("concierge_phone", "")).strip()[:40],
            "active": bool(b.get("active", True))}


def _clean_zone(z: dict) -> dict:
    code = str(z.get("code", "")).strip().upper()[:4]
    name = str(z.get("name", "")).strip()[:80]
    if not code or not name:
        raise HTTPException(400, "Every zone needs a letter and a name.")
    start, end = str(z.get("start", "")).strip(), str(z.get("end", "")).strip()
    if not TIME.match(start) or not TIME.match(end) or start >= end:
        raise HTTPException(400, f"Zone {code}: give its visiting hours as two times, such as 07:00 and 12:00.")
    sectors = []
    for raw in z.get("sectors", []):
        s = " ".join(str(raw).upper().split())
        if not s:
            continue
        if not SECTOR.match(s):
            raise HTTPException(400, f"Zone {code}: {raw} isn't a postcode sector. Write sectors like SW11 4.")
        if s not in sectors:
            sectors.append(s)
    days = sorted({int(d) for d in z.get("days", []) if 0 <= int(d) <= 5})
    return {"code": code, "name": name, "area": str(z.get("area", "")).strip()[:200], "sectors": sectors,
            "start": start, "end": end, "days": days}


def save_config(db: Session, body: dict) -> dict:
    cfg = config(db)
    if "enabled" in body:
        cfg["enabled"] = bool(body["enabled"])
    if "days" in body:
        days = sorted({int(d) for d in body["days"] if 0 <= int(d) <= 5})
        if not days:
            raise HTTPException(400, "Choose at least one route day.")
        cfg["days"] = days
    for k in ("min_orders", "confirm_days_before", "popular_at", "quiet_below", "quiet_surcharge_pence", "minutes_per_stop",
              "partner_hours"):
        if k in body:
            if int(body[k]) < 0:
                raise HTTPException(400, "Numbers here can't be negative.")
            cfg[k] = int(body[k])
    for k in ("send_eta_at", "handover_time"):
        if k in body:
            if not TIME.match(str(body[k])):
                raise HTTPException(400, "Give the time like 19:00.")
            cfg[k] = str(body[k])
    if "confirm_time" in body:
        if not TIME.match(str(body["confirm_time"])):
            raise HTTPException(400, "Give the cut-off time like 18:00.")
        cfg["confirm_time"] = str(body["confirm_time"])
    if "run_anyway" in body:
        cfg["run_anyway"] = sorted({date.fromisoformat(str(d)).isoformat() for d in body["run_anyway"]})
    if "zones" in body:
        zones = [_clean_zone(z) for z in body["zones"]]
        codes = Counter(z["code"] for z in zones)
        if dup := [c for c, n in codes.items() if n > 1]:
            raise HTTPException(400, f"Two zones use the letter {dup[0]}.")
        seen: dict[str, str] = {}
        for z in zones:
            for s in z["sectors"]:
                if s in seen:
                    raise HTTPException(400, f"{s} is in zone {seen[s]} and zone {z['code']}. A sector can only be in one zone.")
                seen[s] = z["code"]
        cfg["zones"] = zones
    if "buildings" in body:
        buildings = [_clean_building(b) for b in body["buildings"]]
        slugs = Counter(b["slug"] for b in buildings)
        if dup := [s for s, n in slugs.items() if n > 1]:
            raise HTTPException(400, f"Two buildings have the link name {dup[0]}.")
        seen: dict[str, str] = {}
        for b in buildings:
            for pc in b["postcodes"]:
                if pc in seen:
                    raise HTTPException(400, f"{pc} is given for {seen[pc]} and {b['name']}.")
                seen[pc] = b["name"]
        cfg["buildings"] = buildings
    row = db.get(SiteSetting, KEY) or SiteSetting(key=KEY)
    row.value = json.dumps({k: cfg[k] for k in DEFAULTS})
    db.add(row)
    db.commit()
    return config(db)


# Looking things up

def sector_of(postcode: str) -> str:
    from app.services.area import sector
    return sector(postcode)


def building_for(cfg: dict, postcode: str | None) -> dict | None:
    pc = _norm_postcode(postcode or "")
    return next((b for b in cfg["buildings"] if b["active"] and pc and pc in b["postcodes"]), None)


def building_by_slug(cfg: dict, slug: str) -> dict | None:
    return next((b for b in cfg["buildings"] if b["active"] and b["slug"] == slug), None)


def zone_for(cfg: dict, postcode: str | None) -> dict | None:
    """The customer's zone; for a partner building, the building itself, shaped like a zone (its own days and hours)."""
    if b := building_for(cfg, postcode):
        return {**b, "code": b["name"], "area": b["address"], "sectors": [], "building": True}
    s = sector_of(postcode or "")
    return next((z for z in cfg["zones"] if s and s in z["sectors"]), None)


def days_for(cfg: dict, zone: dict | None) -> list[int]:
    """A zone's own route days, or the shared ones. With no zone, any route day."""
    if zone and zone["days"]:
        return zone["days"]
    if zone:
        return cfg["days"]
    return sorted(set(cfg["days"]).union(*[z["days"] for z in cfg["zones"]]))


def _t(hhmm: str) -> time:
    return time.fromisoformat(hhmm)


def fits(cfg: dict, zone: dict | None, day: date, starts: time) -> bool:
    """Can this zone book a window starting at `starts` on `day`? Zones off: always."""
    if not cfg["enabled"]:
        return True
    if day.weekday() not in days_for(cfg, zone):
        return False
    return zone is None or _t(zone["start"]) <= starts < _t(zone["end"])


def check(db: Session, postcode: str | None, template: SlotTemplate, day: date) -> None:
    """Refuse a home window that isn't on the customer's route days and hours."""
    cfg = config(db)
    zone = zone_for(cfg, postcode)
    if not fits(cfg, zone, day, template.start):
        raise HTTPException(409, f"We visit {describe(cfg, zone)['text']}. Choose one of those times.")
    if cfg["enabled"] and zone and zone.get("building") and not building_open(zone, datetime.combine(day, template.start)):
        raise HTTPException(409, f"Bookings for that {zone['name']} visit closed {zone['cutoff_hours']} hours before. "
                                 "Choose the next visit.")


def building_open(building: dict, starts: datetime) -> bool:
    """A building visit takes bookings until its cut-off (hours before the visit starts)."""
    from app.services.clock import local_now
    return local_now() <= starts - timedelta(hours=building["cutoff_hours"])


def next_route_start(db: Session, postcode: str | None, collected_by: datetime) -> datetime | None:
    """When a return can come: the start of the zone's block on the next route day after the collection day, skipping
    bank holidays and closed days. None when zones are off or the postcode has no zone."""
    cfg = config(db)
    zone = zone_for(cfg, postcode)
    if not cfg["enabled"] or not zone:
        return None
    from app.services.delivery import closed_days
    start = collected_by.date() + timedelta(days=1)
    closed = closed_days(db, start, start + timedelta(days=28))
    days = days_for(cfg, zone)
    for offset in range(28):
        d = start + timedelta(days=offset)
        if d.weekday() in days and d not in closed:
            return datetime.combine(d, _t(zone["start"]))
    return None


# Words for customers

def _clock(hhmm: str) -> str:
    t = _t(hhmm)
    if t == time(12):
        return "noon"
    h = t.hour % 12 or 12
    return (f"{h}" if not t.minute else f"{h}:{t.minute:02d}") + ("am" if t.hour < 12 else "pm")


def days_text(days: list[int]) -> str:
    names = [WEEKDAY_NAMES[d] + "s" for d in days]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def describe(cfg: dict, zone: dict | None) -> dict:
    """"{name}: Tuesdays, Thursdays and Saturdays, 7am to noon"."""
    days = days_text(days_for(cfg, zone)) if days_for(cfg, zone) else ""
    if not zone:
        return {"on": cfg["enabled"], "zone": None, "days": days, "hours": "", "text": f"on {days}"}
    hours = f"{_clock(zone['start'])} to {_clock(zone['end'])}"
    if zone.get("building"):
        return {"on": cfg["enabled"], "zone": zone["code"], "name": zone["name"], "days": days, "hours": hours,
                "building": {"name": zone["name"], "slug": zone["slug"], "cutoff_hours": zone["cutoff_hours"],
                             "concierge": zone["concierge"]},
                "text": f"{zone['name']} on {days}, {hours}"}
    return {"on": cfg["enabled"], "zone": zone["code"], "name": zone["name"], "days": days, "hours": hours,
            "text": f"{zone['name']} on {days}, {hours}"}


def for_postcode(db: Session, postcode: str | None) -> dict:
    cfg = config(db)
    return describe(cfg, zone_for(cfg, postcode))


# Admin: how the area splits into zones

def coverage(db: Session) -> dict:
    """Every sector in the service area, with its postcode count and zone, so gaps show."""
    cfg = config(db)
    counts = dict(db.execute(select(ServicePostcode.sector, func.count()).group_by(ServicePostcode.sector)).all())
    for s in db.scalars(select(ServiceSector.sector)):
        counts.setdefault(s, 0)
    zone_of = {s: z["code"] for z in cfg["zones"] for s in z["sectors"]}
    sectors = [{"sector": s, "postcodes": n, "zone": zone_of.get(s)} for s, n in sorted(counts.items()) if s]
    totals = Counter()
    for row in sectors:
        totals[row["zone"] or ""] += row["postcodes"]
    return {"sectors": sectors, "postcodes_by_zone": dict(totals),
            "unassigned": [r["sector"] for r in sectors if not r["zone"]],
            "outside_area": sorted(s for s in zone_of if s not in counts)}


# Provisional days: does a route day have enough collections to run?

def cutoff(cfg: dict, day: date) -> datetime:
    return datetime.combine(day - timedelta(days=cfg["confirm_days_before"]), _t(cfg["confirm_time"]))


def collections_by_day(db: Session, start: date, end: date) -> dict[date, int]:
    """Home collections booked per day in [start, end), every zone together (the 8-order rule is per day at launch)."""
    from app.models import Booking, BookingKind, BookingMode, BookingStatus
    rows = db.execute(select(Booking.starts_at).where(
        Booking.kind == BookingKind.collection, Booking.mode == BookingMode.lave_collects,
        Booking.status != BookingStatus.cancelled,
        Booking.starts_at >= datetime.combine(start, time()), Booking.starts_at < datetime.combine(end, time()))).scalars()
    return dict(Counter(t.date() for t in rows))


def day_board(db: Session, start: date, end: date, cfg: dict | None = None) -> dict[date, dict]:
    """For each day in [start, end): {"orders", "status", "popular", "quiet", "surcharge_pence", "confirm_by", "open"}.
    status is confirmed (enough collections, or Admin runs it anyway), provisional (still before its cut-off) or
    short (past its cut-off without enough: closed to new collections)."""
    from app.services.clock import local_now
    cfg = cfg or config(db)
    counts = collections_by_day(db, start, end)
    now = local_now()
    out = {}
    d = start
    while d < end:
        n = counts.get(d, 0)
        by = cutoff(cfg, d)
        confirmed = n >= cfg["min_orders"] or d.isoformat() in cfg["run_anyway"]
        status = "confirmed" if confirmed else "provisional" if now < by else "short"
        quiet = status == "provisional" and n < cfg["quiet_below"]
        out[d] = {"orders": n, "status": status, "popular": n >= cfg["popular_at"], "quiet": quiet,
                  "surcharge_pence": cfg["quiet_surcharge_pence"] if quiet else 0,
                  "confirm_by": by.isoformat(), "open": status != "short"}
        d += timedelta(days=1)
    return out


def check_day_open(db: Session, day: date, postcode: str | None = None) -> dict:
    """Refuse a new collection on a day that missed its cut-off without enough bookings. Returns the day's board.
    Partner building visits are fixed: they always run, with no quiet-day surcharge."""
    cfg = config(db)
    info = day_board(db, day, day + timedelta(days=1), cfg)[day]
    if building_for(cfg, postcode):
        return {**info, "status": "confirmed", "open": True, "quiet": False, "surcharge_pence": 0}
    if cfg["enabled"] and not info["open"]:
        raise HTTPException(409, f"{day:%A} {day.day} {day:%B} isn't running: it didn't reach {cfg['min_orders']} "
                                 "bookings in time. Choose another route day.")
    return info
