"""The website concierge's endpoints: chat for visitors and clients, and the playbook and chat log for staff."""
import logging

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import client_from_token, require_role
from app.config import get_settings
from app.db import get_db
from app.models import Client, ConciergeChat, StaffRole, StaffUser
from app.services.concierge import agent

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/concierge", tags=["concierge"])
staff_router = APIRouter(prefix="/api/staff/concierge", tags=["staff"])
ops = require_role(StaffRole.admin, StaffRole.operator)
admin_only = require_role(StaffRole.admin)

UNAVAILABLE = "The concierge is resting just now. The atelier can help: hello@lavelondon.com or +44 7763 566 145."


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=agent.MAX_MESSAGE_CHARS)
    chat: str | None = Field(default=None, max_length=60)


class RatingIn(BaseModel):
    chat: str = Field(max_length=60)
    rating: int = Field(ge=-1, le=1)
    note: str = Field(default="", max_length=1000)


def _visitor(lave_client: str | None = Cookie(default=None), db: Session = Depends(get_db)) -> Client | None:
    # The website's own sign-in cookie only: the chat runs on lavelondon.com.
    return client_from_token(db, lave_client)


@router.get("/status")
def status():
    return {"enabled": get_settings().concierge_enabled}


@router.post("/chat")
def chat(body: ChatIn, request: Request, client: Client | None = Depends(_visitor), db: Session = Depends(get_db)):
    s = get_settings()
    if not s.concierge_enabled:
        raise HTTPException(503, UNAVAILABLE)
    from app.services import accounts
    who = f"client:{client.id}" if client else f"ip:{request.client.host if request.client else '?'}"
    if not accounts.allow(f"concierge:{who}", s.concierge_messages_per_hour, 3600):
        raise HTTPException(429, "That's a lot of questions for one hour. Try again a little later, or call the atelier.")
    convo = agent.chat_for(db, body.chat, client)
    try:
        out = agent.reply(db, convo, client, body.message)
    except Exception:
        log.exception("Concierge reply failed")
        db.rollback()
        raise HTTPException(503, UNAVAILABLE)
    db.commit()
    return {"chat": convo.token, **out}


@router.post("/feedback")
def feedback(body: RatingIn, client: Client | None = Depends(_visitor), db: Session = Depends(get_db)):
    convo = db.scalar(select(ConciergeChat).where(ConciergeChat.token == body.chat))
    if not convo or (convo.client_id and (not client or client.id != convo.client_id)):
        raise HTTPException(404, "Chat not found.")
    agent.rate(db, convo, body.rating, body.note)
    db.commit()
    return {"ok": True}


# Staff: read the chats, and keep the playbook (the concierge's lessons)

class PlaybookIn(BaseModel):
    text: str = Field(max_length=8000)


@staff_router.get("")
def overview(rating: int | None = None, db: Session = Depends(get_db), staff: StaffUser = Depends(ops)):
    q = select(ConciergeChat).order_by(ConciergeChat.updated_at.desc()).limit(100)
    if rating is not None:
        q = q.where(ConciergeChat.rating == rating)
    return {"enabled": get_settings().concierge_enabled, "playbook": agent.playbook(db),
            "chats": [agent.summary(c) for c in db.scalars(q)]}


@staff_router.get("/chats/{chat_id}")
def read_chat(chat_id: int, db: Session = Depends(get_db), staff: StaffUser = Depends(ops)):
    c = db.get(ConciergeChat, chat_id)
    if not c:
        raise HTTPException(404, "Chat not found.")
    name = None
    if c.client_id and (cl := db.get(Client, c.client_id)):
        name = cl.full_name
    return {**agent.summary(c), "client_name": name, "transcript": c.transcript}


@staff_router.post("/chats/{chat_id}/reviewed")
def mark_reviewed(chat_id: int, db: Session = Depends(get_db), staff: StaffUser = Depends(ops)):
    c = db.get(ConciergeChat, chat_id)
    if not c:
        raise HTTPException(404, "Chat not found.")
    c.reviewed = True
    db.commit()
    return {"ok": True}


@staff_router.put("/playbook")
def save_playbook(body: PlaybookIn, db: Session = Depends(get_db), staff: StaffUser = Depends(admin_only)):
    agent.set_playbook(db, body.text or agent.PLAYBOOK_DEFAULT)
    db.commit()
    return {"playbook": agent.playbook(db)}
