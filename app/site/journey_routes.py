"""Customer-journey pages: invite links, "How did we do?" after delivery, and stopping check-in emails."""
import secrets

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import Client, Order, OrderFeedback
from app.services import journey
from app.site.routes import render
from app.site.store import site_dependency

router = APIRouter(include_in_schema=False, dependencies=[Depends(site_dependency)])
REF_COOKIE = "lave_ref"


@router.get("/r/{code}/")
def invite(code: str, db: Session = Depends(get_db)):
    """An invite link: remember who sent it for 30 days, then start the sign-up."""
    response = RedirectResponse("/account/register/?invited=1", status_code=303)
    if journey.inviter_for(db, code):
        response.set_cookie(REF_COOKIE, code.upper()[:16], max_age=30 * 24 * 3600, httponly=True, samesite="lax",
                            secure=get_settings().site_url.startswith("https"), path="/")
    return response


def _feedback(db: Session, ref: str, key: str) -> OrderFeedback:
    order = db.scalar(select(Order).where(Order.ref == ref))
    fb = db.scalar(select(OrderFeedback).where(OrderFeedback.order_id == order.id)) if order else None
    if not fb or not key or not secrets.compare_digest(key, fb.key):
        raise HTTPException(404)
    return fb


@router.get("/feedback/{ref}/", response_class=HTMLResponse)
def feedback_page(request: Request, ref: str, key: str = "", score: int | None = None, db: Session = Depends(get_db)):
    fb = _feedback(db, ref, key)
    if score is not None:
        journey.record_feedback(db, fb, score=score)
    return render(request, "site/feedback.html", fb=fb, key=key, saved=False,
                  review_url=get_settings().google_review_url if (fb.score or 0) >= 4 else "")


@router.post("/feedback/{ref}/", response_class=HTMLResponse)
def feedback_save(request: Request, ref: str, key: str = Form(""), score: int | None = Form(None), note: str = Form(""),
                  db: Session = Depends(get_db)):
    fb = _feedback(db, ref, key)
    journey.record_feedback(db, fb, score=score, note=note)
    return render(request, "site/feedback.html", fb=fb, key=key, saved=True,
                  review_url=get_settings().google_review_url if (fb.score or 0) >= 4 else "")


@router.get("/emails/off/{client_id}/{token}/", response_class=HTMLResponse)
def nudges_off(request: Request, client_id: int, token: str, db: Session = Depends(get_db)):
    client = db.get(Client, client_id)
    if not client or not secrets.compare_digest(token, journey.unsubscribe_token(client)):
        raise HTTPException(404)
    client.nudges_off = True
    db.commit()
    return render(request, "site/auth_check_email.html", heading="Done: no more check-in notes",
                  message="We won't send you reminders or suggestions any more. You'll still get emails about your "
                          "bookings, orders and receipts.", email="", dev_email=None)
