"""Zones and route days: which days and times the van visits each part of the area.

Plan agreed with Stanley on 15 Dec 2026 (launch route and collection plan):
- Route days run 48 hours apart: Tuesday, Thursday and Saturday at launch. Only route days can be booked, so a quiet
  day never appears.
- The area is split into zones on postcode sectors. At launch one van covers every zone on each route day, in time
  blocks: A (Nine Elms & Battersea Park, concierge buildings) in the morning, C (West Battersea) at midday, B (Between
  the Commons) late afternoon and evening, when people are home. Customers only see their own zone's windows.
- Returns go on the next route day ("Back on your next route day, usually 48 hours").
- Once a zone regularly passes about 16 orders a day it gets its own day pair: give it its own days here.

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
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

DEFAULTS = {
    "enabled": False,       # switched on for the live site by migration 0011 (tests and fresh installs start off)
    "days": [1, 3, 5],      # Tuesday, Thursday, Saturday (0 = Monday)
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
    cfg["zones"] = [{**{"area": "", "days": []}, **z} for z in cfg["zones"]]
    return cfg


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
    row = db.get(SiteSetting, KEY) or SiteSetting(key=KEY)
    row.value = json.dumps({k: cfg[k] for k in DEFAULTS})
    db.add(row)
    db.commit()
    return config(db)


# Looking things up

def sector_of(postcode: str) -> str:
    from app.services.area import sector
    return sector(postcode)


def zone_for(cfg: dict, postcode: str | None) -> dict | None:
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
