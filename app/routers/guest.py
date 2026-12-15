"""Booking before there's an account (Stanley, 14 December 2026: "book first, account last").

Someone new sees postcode, collection times and return times straight away, with no sign-in. When they've chosen,
they give their name, email and mobile, and /api/guest/start opens their account quietly: no password, no email to
confirm first. They're signed in on that device, their address is saved, and the normal booking finishes the job
(card, then /api/me/bookings).

If the email already has a LAVE account we never sign anyone in on an unverified email: we email that account a
sign-in link back to the booking page instead, and the page keeps their choices on the device meanwhile.
"""
from datetime import date, datetime

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import serializers as ser
from app.auth import CLIENT_COOKIE, issue_client_token
from app.config import get_settings
from app.db import get_db
from app.models import Address, Client
from app.routers.client import PHONE_NEEDED, earliest_return_for, terms_for
from app.schemas import AddressIn

router = APIRouter(prefix="/api/guest", tags=["guest"])

ALREADY = ("You already have a LAVE account with this email. We've emailed you a sign-in link: open it on this device "
           "and your booking will be waiting where you left it.")


class GuestStart(BaseModel):
    first_name: str = Field(min_length=1, max_length=120)
    last_name: str = Field("", max_length=120)
    email: str = Field(min_length=3, max_length=254)
    phone: str = Field(min_length=6, max_length=40)
    address: AddressIn
    website: str = ""  # a field people never see: bots fill it in
    t: str = ""        # when the form was shown (bot_guard)


@router.get("/terms")
def guest_terms(lave_list: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    """The booking screen's prices and notes for someone who isn't signed in (so not a member)."""
    return terms_for(db, None, lave_list)


@router.get("/earliest-return")
def guest_earliest_return(collection_end: datetime, postcode: str | None = None, db: Session = Depends(get_db)):
    return earliest_return_for(db, collection_end, postcode=postcode)


@router.post("/start")
def start(body: GuestStart, request: Request, response: Response, lave_ref: str | None = Cookie(default=None),
          db: Session = Depends(get_db)):
    from app.services import accounts, area, bot_guard, sms
    ip = request.client.host if request.client else "?"
    if bot_guard.caught(honeypot=body.website, token=body.t, names=(body.first_name, body.last_name), ip=ip):
        raise HTTPException(400, "Something went wrong. Refresh the page and try again.")
    if not accounts.allow(f"guest-start:{ip}", limit=10, window_seconds=60 * 60):
        raise HTTPException(429, "Too many bookings started from this connection. Try again in an hour.")
    email = accounts.normalise_email(body.email)
    if not accounts.valid_email(email):
        raise HTTPException(400, "Enter a valid email address.")
    phone = sms.valid_phone(body.phone)
    if not phone:
        raise HTTPException(400, PHONE_NEEDED)
    if not area.in_zone(db, area.normalise(body.address.postcode)):
        raise HTTPException(400, area.OUT_OF_AREA)
    if db.scalar(select(Client).where(Client.email == email)):
        if accounts.allow(f"link:{email}", limit=5, window_seconds=60 * 60):
            accounts.send_signin_link(db, email, "/book/")
        raise HTTPException(409, ALREADY)
    client = Client(email=email, first_name=body.first_name.strip()[:120], last_name=body.last_name.strip()[:120], phone=phone)
    db.add(client)
    db.flush()
    db.add(Address(client_id=client.id, is_default=True, **body.address.model_dump(exclude={"is_default"})))
    db.commit()
    if lave_ref:  # came through a member's invite link
        from app.services import journey
        journey.record_referral(db, client, lave_ref)
    db.refresh(client)
    s = get_settings()
    response.set_cookie(CLIENT_COOKIE, issue_client_token(client), httponly=True, samesite="lax",
                        secure=s.site_url.startswith("https"), max_age=s.client_session_hours * 3600, path="/")
    return ser.client(client)
