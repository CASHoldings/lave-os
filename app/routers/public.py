from datetime import timedelta, date, datetime

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import serializers as ser
from app.auth import decode_wp_sso, issue_client_token
from app.config import get_settings
from app.db import get_db
from app.models import BookingMode, Client, Service, WindowType
from app.site import store
from app.schemas import AreaWaitlistIn, SlotChoice, WpExchange
from pydantic import BaseModel
from app.services import payments
from app.services import delivery, routes
from app.services.slots import available_slots

router = APIRouter(prefix="/api", tags=["public"])


from app.services.billing import START_NOW_MEMBERSHIP  # noqa: E402


@router.get("/config")
def config(db: Session = Depends(get_db)):
    s = get_settings()
    PLANS = store.load(db).plans
    return {
        "stripe_publishable_key": s.stripe_publishable_key or None,
        "wp_login_url": s.wp_login_url,
        "booking_horizon_days": s.booking_horizon_days,
        "routes_on": routes.config(db)["enabled"],
        "hold_minutes": delivery.config(db)["hold_minutes"],
        "hold_extra_minutes": delivery.config(db)["hold_extra_minutes"],
        "start_now_membership": START_NOW_MEMBERSHIP,
        "plans": [
            {"code": p["code"], "name": p["name"], "tier": p["tier"], "tagline": p["tagline"],
             "price_pence": p["price_pence"], "annual_pence": p["annual_pence"], "includes": p["headline"],
             "builds_on": p["builds_on"] or None,
             "available": bool(s.stripe_price_for(p["code"]) or (s.stripe_enabled and p["price_pence"] > 0)),
             "annual_available": bool(s.stripe_price_for(p["code"], "year") or (s.stripe_enabled and p["annual_pence"] > 0))}
            for p in PLANS
        ],
    }


@router.get("/services")
def services(db: Session = Depends(get_db)):
    rows = db.scalars(select(Service).where(Service.active.is_(True)).order_by((Service.product_category == "").asc(), Service.sort, Service.name))
    return [ser.service(s) for s in rows]


@router.get("/slots")
def slots(
    start: date,
    days: int = Query(5, ge=1, le=14),
    window: WindowType = WindowType.hour,
    mode: BookingMode = BookingMode.lave_collects,
    after: datetime | None = None,
    postcode: str | None = None,
    any_day: bool = False,
    leg: str = "",
    db: Session = Depends(get_db),
):
    """Open windows. Customers see only their route days and their zone's hours (routes.py); staff booking by phone
    can ask for any day (any_day), and the booking itself is still checked. Each slot says whether its day is
    confirmed or provisional; for a collection (leg=collection), days that missed their cut-off are left out."""
    found = available_slots(db, start, days, window, mode, not_before=after, postcode=postcode, zoned=not any_day)
    cfg = routes.config(db)
    if not cfg["enabled"] or not found:
        return [ser.slot(s) for s in found]
    board = routes.day_board(db, start, start + timedelta(days=days + 1), cfg)
    if routes.building_for(cfg, postcode):  # a partner building's visits always run
        board = {d: {**x, "status": "confirmed", "open": True, "popular": False, "quiet": False, "surcharge_pence": 0}
                 for d, x in board.items()}
    out = []
    for s in found:
        info = board.get(s.day)
        if info and leg == "collection" and not info["open"] and not any_day:
            continue
        out.append({**ser.slot(s), "route_day": info and {**info, "min_orders": cfg["min_orders"]}})
    return out


@router.get("/route")
def route_for(postcode: str | None = None, db: Session = Depends(get_db)):
    """When the van visits this postcode: {"on", "zone", "name", "days", "hours", "text"}."""
    return routes.for_postcode(db, postcode)


class HoldIn(BaseModel):
    collection: SlotChoice
    delivery: SlotChoice | None = None


def _hold_out(rows) -> dict:
    return {"expires_at": rows[0].expires_at.isoformat(),
            "legs": [{"leg": h.leg, "template_id": h.template_id, "day": h.starts_at.date().isoformat(),
                      "starts_at": h.starts_at.isoformat(), "ends_at": h.ends_at.isoformat()} for h in rows]}


@router.post("/hold")
def hold_slot(body: HoldIn, request: Request, response: Response, lave_hold: str | None = Cookie(default=None),
              db: Session = Depends(get_db)):
    """Keep the chosen collection (and return) slot while the customer shops (Stanley, 14 Dec 2026; 30 minutes from
    15 Dec, set in Admin)."""
    from app.services import accounts
    from app.services import slots as slot_svc
    ip = request.client.host if request.client else "?"
    if not accounts.allow(f"hold:{ip}", limit=30, window_seconds=60 * 60):
        raise HTTPException(429, "Too many slots reserved from this connection. Try again in an hour.")
    token, rows = slot_svc.hold(db, lave_hold, (body.collection.template_id, body.collection.day),
                                (body.delivery.template_id, body.delivery.day) if body.delivery else None)
    db.commit()
    _hold_cookies(response, token, rows)
    return _hold_out(rows)


def _hold_cookies(response: Response, token: str, rows) -> None:
    from app.services import slots as slot_svc
    from app.services.clock import local_now
    s = get_settings()
    left = max(60, int((rows[0].expires_at - local_now()).total_seconds()))
    response.set_cookie(slot_svc.HOLD_COOKIE, token, httponly=True, samesite="lax", secure=s.site_url.startswith("https"),
                        max_age=left, path="/")
    # Readable by the page, so every page can show "Collection reserved until …" (static/site/site.js).
    response.set_cookie("lave_held", rows[0].expires_at.strftime("%H:%M"), samesite="lax", secure=s.site_url.startswith("https"),
                        max_age=left, path="/")


@router.post("/hold/extend")
def extend_hold(response: Response, lave_hold: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    """"Need more time? +15 minutes" (Stanley, 15 Dec 2026)."""
    from app.services import slots as slot_svc
    rows = slot_svc.extend(db, lave_hold)
    db.commit()
    _hold_cookies(response, lave_hold, rows)
    return _hold_out(rows)


@router.get("/hold")
def get_hold(lave_hold: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    from app.services import slots as slot_svc
    rows = slot_svc.current_hold(db, lave_hold)
    if not rows:
        raise HTTPException(404, "No slot reserved.")
    return _hold_out(rows)


@router.delete("/hold")
def drop_hold(response: Response, lave_hold: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    from app.services import slots as slot_svc
    slot_svc.release(db, lave_hold)
    db.commit()
    response.delete_cookie(slot_svc.HOLD_COOKIE, path="/")
    response.delete_cookie("lave_held", path="/")
    return {"ok": True}


@router.post("/auth/wp-exchange")
def wp_exchange(body: WpExchange, db: Session = Depends(get_db)):
    """Swap a WordPress-signed token for a LAVE OS client session, creating the client on first visit."""
    claims = decode_wp_sso(body.token)
    wp_id = int(claims["sub"])
    email = claims["email"].lower().strip()

    client = db.scalar(select(Client).where(Client.wp_user_id == wp_id))
    if not client:
        # Never attach a WordPress login to an existing LAVE account by email alone: WordPress doesn't prove the
        # person owns that email. They sign in on the LAVE site instead, which does.
        if db.scalar(select(Client).where(Client.email == email)):
            raise HTTPException(409, "There's already a LAVE account for this email. Sign in on lavelondon.com to continue.")
        client = Client(email=email, wp_user_id=wp_id)
        db.add(client)
    if not client.first_name:
        client.first_name = claims.get("first_name", "")
    if not client.last_name:
        client.last_name = claims.get("last_name", "")
    db.commit()
    db.refresh(client)
    return {"token": issue_client_token(client), "client": ser.client(client)}


@router.post("/stripe/webhook", include_in_schema=False)
async def stripe_webhook(request: Request, stripe_signature: str | None = Header(default=None), db: Session = Depends(get_db)):
    payload = await request.body()
    return {"handled": payments.handle_webhook(db, payload, stripe_signature)}


# Service area

@router.get("/area/check")
def area_check(postcode: str, db: Session = Depends(get_db)):
    from app.services import area
    pc = area.normalise(postcode)
    ok = area.in_zone(db, pc)
    return {"postcode": pc, "in_zone": ok, "message": "" if ok else area.OUT_OF_AREA}


@router.post("/area/waitlist", status_code=201)
def area_waitlist(body: AreaWaitlistIn, request: Request, db: Session = Depends(get_db)):
    """Out of the area: leave details, and LAVE lets them know when it reaches them."""
    from app.services import accounts, area
    if not accounts.allow("area-waitlist:" + (request.client.host if request.client else "?"), 10, 3600):
        raise HTTPException(429, "Too many attempts. Try again later.")
    area.join_waitlist(db, name=body.name, email=str(body.email), phone=body.phone, postcode=body.postcode,
                       services=body.services)
    return {"ok": True, "message": "Thank you. We'll let you know as soon as we reach you."}
