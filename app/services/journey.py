"""The customer journey around an order: founding members, referrals, feedback after delivery, and check-in emails.

Runs from notices.reminder_loop (`run`), so everything here is safe to call again and again: each email is sent once,
recorded in ClientNudge or OrderFeedback.
"""
import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (Client, ClientNudge, Membership, MembershipPlan, MembershipStatus, Order, OrderEvent,
                        OrderFeedback, OrderStatus)
from app.services import letters
from app.services.clock import local_now

log = logging.getLogger("lave.journey")

# Founding members
FOUNDING_CAP_DEFAULT = 100

# Referrals: account credit, in pence. The friend's arrives once they've confirmed their email; the inviter's once
# the friend's first order is paid. Change them under Settings → Journey.
FRIEND_CREDIT_DEFAULT = 1000
INVITER_CREDIT_DEFAULT = 1500

# Check-ins
ALLOWANCE_DAY = 20          # from this day of the month, members who haven't booked get a note
FEEDBACK_AFTER = timedelta(hours=24)
FEEDBACK_WINDOW = timedelta(days=7)   # an order delivered longer ago than this is never asked about
WINBACK_DAYS = (30, 90)
QUIET_DAYS = 60             # pay-as-you-go clients with no order for this long
UPGRADE_EVERY = timedelta(days=180)


def _site() -> str:
    return get_settings().site_url.rstrip("/")


def _setting_int(db: Session, key: str, default: int) -> int:
    from app.services.shop import setting
    try:
        return int(setting(db, key, str(default)))
    except ValueError:
        return default


def settings(db: Session) -> dict:
    return {"founding_cap": _setting_int(db, "founding_cap", FOUNDING_CAP_DEFAULT),
            "friend_credit_pence": _setting_int(db, "referral_friend_pence", FRIEND_CREDIT_DEFAULT),
            "inviter_credit_pence": _setting_int(db, "referral_inviter_pence", INVITER_CREDIT_DEFAULT),
            "google_review_url": get_settings().google_review_url}


def save_settings(db: Session, data: dict) -> dict:
    from app.services.shop import set_setting
    for key, name in (("founding_cap", "founding_cap"), ("friend_credit_pence", "referral_friend_pence"),
                      ("inviter_credit_pence", "referral_inviter_pence")):
        if data.get(key) is not None:
            set_setting(db, name, str(max(0, int(data[key]))))
    db.commit()
    return settings(db)


# Founding members ------------------------------------------------------------------------------------------------

def founding_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Membership).where(Membership.founding_number.is_not(None))) or 0


def founding_places(db: Session) -> dict:
    cap = _setting_int(db, "founding_cap", FOUNDING_CAP_DEFAULT)
    taken = founding_count(db)
    return {"cap": cap, "taken": taken, "left": max(0, cap - taken), "open": taken < cap}


def make_founding(db: Session, membership: Membership) -> int | None:
    """Give a newly active membership the next founding number, while places are left. Keeps an existing number."""
    if membership.founding_number:
        return membership.founding_number
    places = founding_places(db)
    if not places["open"]:
        return None
    membership.founding_number = (db.scalar(select(func.max(Membership.founding_number))) or 0) + 1
    db.flush()
    return membership.founding_number


# Referrals -------------------------------------------------------------------------------------------------------

def referral_code(db: Session, client: Client) -> str:
    if not client.referral_code:
        while True:
            code = secrets.token_urlsafe(6).replace("-", "").replace("_", "")[:8].upper()
            if len(code) == 8 and not db.scalar(select(Client.id).where(Client.referral_code == code)):
                break
        client.referral_code = code
        db.commit()
    return client.referral_code


def invite_url(db: Session, client: Client) -> str:
    return f"{_site()}/r/{referral_code(db, client)}/"


def inviter_for(db: Session, code: str | None) -> Client | None:
    code = (code or "").strip().upper()[:16]
    return db.scalar(select(Client).where(Client.referral_code == code, Client.deleted_at.is_(None))) if code else None


def record_referral(db: Session, friend: Client, code: str | None) -> bool:
    """A new account made through an invite link. Only once, never self, never for an account that has ordered."""
    inviter = inviter_for(db, code)
    if not inviter or inviter.id == friend.id or friend.referred_by_id:
        return False
    if db.scalar(select(Order.id).where(Order.client_id == friend.id).limit(1)):
        return False
    friend.referred_by_id = inviter.id
    db.commit()
    return True


def referral_summary(db: Session, client: Client) -> dict:
    friends = db.scalars(select(Client).where(Client.referred_by_id == client.id)).all()
    return {"joined": len(friends), "rewarded": sum(1 for f in friends if f.referral_rewarded_at)}


def _sent(db: Session, client_id: int, kind: str, period: str = "") -> bool:
    return bool(db.scalar(select(ClientNudge.id).where(ClientNudge.client_id == client_id, ClientNudge.kind == kind,
                                                      ClientNudge.period == period)))


def _mark(db: Session, client_id: int, kind: str, period: str = "") -> None:
    db.add(ClientNudge(client_id=client_id, kind=kind, period=period, sent_at=local_now()))
    db.commit()


def reward_referrals(db: Session) -> int:
    """Credit friends once they've confirmed their email, and inviters once the friend's first order is paid."""
    from app.services.billing import add_credit, pounds
    s = settings(db)
    done = 0
    friends = db.scalars(select(Client).where(Client.referred_by_id.is_not(None), Client.email_verified_at.is_not(None),
                                              Client.deleted_at.is_(None))).all()
    for friend in friends:
        inviter = db.get(Client, friend.referred_by_id)
        if not inviter:
            continue
        if s["friend_credit_pence"] and not _sent(db, friend.id, "referral-welcome"):
            add_credit(db, friend, s["friend_credit_pence"], f"Welcome from {inviter.first_name or 'a LAVE member'}",
                       by="referral")
            _mark(db, friend.id, "referral-welcome")
            letters.send(friend.email, f"{inviter.first_name or 'A friend'} invited you to LAVE", friend.first_name, [
                f"{inviter.first_name or 'A LAVE member'} thought you'd like LAVE, so there's {pounds(s['friend_credit_pence'])} "
                "of credit on your account towards your first collection.",
                letters.Button("Book your first collection", f"{_site()}/book/"),
            ], letters.SOON)
            done += 1
        if friend.referral_rewarded_at:
            continue
        paid = db.scalar(select(Order.id).where(Order.client_id == friend.id, Order.paid_at.is_not(None)).limit(1))
        if paid:
            friend.referral_rewarded_at = local_now()
            if s["inviter_credit_pence"]:
                add_credit(db, inviter, s["inviter_credit_pence"], f"Thank you for introducing {friend.first_name}",
                           by="referral")
            db.commit()
            if inviter.email and s["inviter_credit_pence"]:
                letters.send(inviter.email, "Thank you for introducing a friend to LAVE", inviter.first_name, [
                    f"{friend.first_name or 'Your friend'} has had their first LAVE collection. As a thank you, there's "
                    f"{pounds(s['inviter_credit_pence'])} of credit on your account, towards an extra bag or a repair.",
                    letters.Button("Invite someone else", f"{_site()}/account/"),
                ])
            done += 1
    return done


# Feedback after delivery -----------------------------------------------------------------------------------------

def _delivered_at(db: Session, order: Order) -> datetime | None:
    return db.scalar(select(func.max(OrderEvent.at)).where(OrderEvent.order_id == order.id,
                                                           OrderEvent.status == OrderStatus.delivered.value,
                                                           OrderEvent.garment_id.is_(None)))


def feedback_url(fb: OrderFeedback, score: int | None = None) -> str:
    return f"{_site()}/feedback/{fb.order.ref}/?key={fb.key}" + (f"&score={score}" if score else "")


def ask_feedback(db: Session, now: datetime | None = None) -> int:
    """Once per order, 24 hours after delivery: "How did we do?" with five one-click scores."""
    now = now or local_now()
    asked = set(db.scalars(select(OrderFeedback.order_id)))
    sent = 0
    for order in db.scalars(select(Order).where(Order.status == OrderStatus.delivered)):
        if order.id in asked or not order.client or not order.client.email or order.client.deleted_at:
            continue
        at = _delivered_at(db, order)
        if not at or not (now - FEEDBACK_WINDOW <= at <= now - FEEDBACK_AFTER):
            continue
        fb = OrderFeedback(order_id=order.id, client_id=order.client_id, asked_at=now)
        db.add(fb)
        db.commit()
        db.refresh(fb)
        letters.send(order.client.email, "How did we do?", order.client.first_name, [
            f"Your pieces from order {order.ref} came home yesterday. How did we do? "
            "Pick a score out of 5; one click is all it takes.",
            letters.Rating([(str(n), feedback_url(fb, n)) for n in range(5, 0, -1)]),
            "If anything wasn't right, tell us and we'll put it right.",
        ])
        sent += 1
    return sent


def record_feedback(db: Session, fb: OrderFeedback, score: int | None = None, note: str | None = None) -> OrderFeedback:
    first_answer = fb.score is None
    if score is not None and 1 <= score <= 5:
        fb.score = score
        fb.answered_at = fb.answered_at or local_now()
    if note is not None:
        fb.note = note.strip()[:2000]
    db.commit()
    if fb.score is not None and fb.score <= 3 and (first_answer or note):
        from app.services import alerts
        alerts.report(f"Feedback {fb.score}/5 on {fb.order.ref}",
                      f"{fb.client.full_name} ({fb.client.email}) scored order {fb.order.ref} {fb.score}/5."
                      + (f"\n\n{fb.note}" if fb.note else "") + f"\n\n{_site()}/admin#/orders/{fb.order_id}")
    return fb


def feedback_list(db: Session, limit: int = 100) -> dict:
    rows = db.scalars(select(OrderFeedback).where(OrderFeedback.score.is_not(None))
                      .order_by(OrderFeedback.answered_at.desc()).limit(limit)).all()
    asked = db.scalar(select(func.count()).select_from(OrderFeedback)) or 0
    scores = [r.score for r in db.scalars(select(OrderFeedback).where(OrderFeedback.score.is_not(None)))]
    return {
        "asked": asked, "answered": len(scores),
        "average": round(sum(scores) / len(scores), 2) if scores else None,
        "items": [{"order_id": r.order_id, "ref": r.order.ref, "client_id": r.client_id, "client": r.client.full_name,
                   "score": r.score, "note": r.note, "answered_at": r.answered_at.isoformat() if r.answered_at else None}
                  for r in rows],
    }


# Check-in emails: allowance, upgrade, win-back ---------------------------------------------------------------------

def unsubscribe_token(client: Client) -> str:
    msg = f"nudges-off:{client.id}".encode()
    return hmac.new(get_settings().secret_key.encode(), msg, hashlib.sha256).hexdigest()[:24]


def unsubscribe_url(client: Client) -> str:
    return f"{_site()}/emails/off/{client.id}/{unsubscribe_token(client)}/"


def _nudge(db: Session, client: Client, kind: str, period: str, subject: str, blocks: list) -> bool:
    if client.nudges_off or not client.email or client.deleted_at or _sent(db, client.id, kind, period):
        return False
    _mark(db, client.id, kind, period)
    letters.send(client.email, subject, client.first_name, [
        *blocks, f"Prefer not to get notes like this? Stop them here: {unsubscribe_url(client)}"])
    return True


def _next_event_line(db: Session) -> list:
    from app.services import content, experiences
    events = content.upcoming_events(db)
    if not events:
        return []
    e = events[0]
    return [f"Our next member evening is {e.title}, {content.event_when(e.event_starts_at, e.event_ends_at)}.",
            letters.Button("See the event", f"{_site()}{experiences.url(e)}")]


def _month_start(d: datetime) -> datetime:
    return d.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _orders_between(db: Session, client_id: int, start: datetime, end: datetime) -> int:
    return db.scalar(select(func.count()).select_from(Order).where(
        Order.client_id == client_id, Order.status != OrderStatus.cancelled,
        Order.created_at >= start, Order.created_at < end)) or 0


def allowance_nudges(db: Session, now: datetime | None = None) -> int:
    """From the 20th, active members who haven't booked this month: their collection is waiting."""
    now = now or local_now()
    if now.day < ALLOWANCE_DAY:
        return 0
    start, period = _month_start(now), now.strftime("%Y-%m")
    sent = 0
    for m in db.scalars(select(Membership).where(Membership.status == MembershipStatus.active)):
        if not m.is_active or _orders_between(db, m.client_id, start, now + timedelta(days=1)):
            continue
        if _nudge(db, m.client, "allowance", period, "Your LAVE collection this month", [
            f"You haven't booked a collection yet this {now.strftime('%B')}, and your {m.plan.value.title()} "
            "allowance is waiting. It doesn't carry over to next month.",
            letters.Button("Book a collection", f"{_site()}/book/")]):
            sent += 1
    return sent


def upgrade_nudges(db: Session, now: datetime | None = None) -> int:
    """Essence members who booked 2 or more times in each of the last two months: Elevate may suit them better."""
    now = now or local_now()
    this_month = _month_start(now)
    last = _month_start(this_month - timedelta(days=1))
    before = _month_start(last - timedelta(days=1))
    sent = 0
    for m in db.scalars(select(Membership).where(Membership.status == MembershipStatus.active,
                                                 Membership.plan == MembershipPlan.essence)):
        if not m.is_active:
            continue
        if _orders_between(db, m.client_id, before, last) < 2 or _orders_between(db, m.client_id, last, this_month) < 2:
            continue
        recent = db.scalar(select(func.max(ClientNudge.sent_at)).where(ClientNudge.client_id == m.client_id,
                                                                       ClientNudge.kind == "upgrade"))
        if recent and recent > now - UPGRADE_EVERY:
            continue
        if _nudge(db, m.client, "upgrade", now.strftime("%Y-%m"), "A LAVE plan that fits how you use us", [
            "You've booked with us at least twice a month lately. Elevate includes weekly collection with one-hour "
            "windows, 2 bags, a repair and a storage box each month, so it may suit you better than Essence.",
            letters.Button("Compare plans", f"{_site()}/memberships/#compare")]):
            sent += 1
    return sent


def winback_nudges(db: Session, now: datetime | None = None) -> int:
    """30 and 90 days after a membership ends, and 60 days after a pay-as-you-go client's last order."""
    now = now or local_now()
    sent = 0
    for m in db.scalars(select(Membership).where(Membership.status == MembershipStatus.cancelled)):
        ended = m.updated_at
        if not ended:
            continue
        for days in WINBACK_DAYS:
            # Only the step that's due now: a membership that ended long before this was built gets nothing.
            if ended <= now - timedelta(days=days) and ended > now - timedelta(days=days + 7):
                if _nudge(db, m.client, f"winback-{days}", "", "We've missed caring for your wardrobe", [
                    "It's been a little while since your LAVE membership ended, and we'd love to look after your "
                    "pieces again. Your Wardrobe and care preferences are still here, so picking up takes a minute.",
                    *_next_event_line(db),
                    letters.Button("Come back to LAVE", f"{_site()}/memberships/")]):
                    sent += 1
    quiet_since = now - timedelta(days=QUIET_DAYS)
    last_orders = db.execute(select(Order.client_id, func.max(Order.created_at)).where(Order.status != OrderStatus.cancelled)
                             .group_by(Order.client_id)).all()
    for client_id, last in last_orders:
        if not last or not (quiet_since - timedelta(days=7) < last <= quiet_since):
            continue
        client = db.get(Client, client_id)
        if client.membership and client.membership.status == MembershipStatus.active:
            continue
        if _nudge(db, client, "quiet", last.strftime("%Y-%m-%d"), "Your LAVE Wardrobe is waiting", [
            "It's been two months since your last LAVE collection. Everything we've cared for is in your Wardrobe, "
            "so you can book the same pieces again in a couple of taps.",
            *_next_event_line(db),
            letters.Button("Book these again", f"{_site()}/account/wardrobe/")]):
            sent += 1
    return sent


def run(db: Session, daily: bool) -> dict:
    """Called every few minutes; the check-in emails only once a day."""
    out = {"feedback": ask_feedback(db), "referrals": reward_referrals(db)}
    if daily:
        out.update(allowance=allowance_nudges(db), upgrade=upgrade_nudges(db), winback=winback_nudges(db))
    return out
