"""The client approves or declines a changed order by link, instead of a phone call (Stanley, 15 Dec 2026).

When the atelier's review differs from the booking, or prices a quoted piece, the order waits in "Awaiting customer
call" (billing.revisions). Staff can then email the client a link: the page shows what changed, every piece with its
price, and what we'll charge or credit. Approve does what "Agreed: settle the difference" does after a call: the
order moves on to Inspected and the difference is charged to the saved card or credited. Decline leaves the order on
hold with the client's reason in the call notes, for staff to call or return the pieces uncleaned.

The link is signed and names the order and what it showed (a fingerprint of the changes and prices), so a link sent
before staff changed the order again stops working. Nothing new is stored: sends and answers go in the order's
events and call notes.
"""
import hashlib
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Order, OrderStatus

TYP = "quote-approval"
DAYS = 14
SENT, APPROVED, DECLINED = "approval_link_sent", "approved_by_link", "declined_by_link"


def fingerprint(db: Session, order: Order) -> str:
    from app.services import billing
    shown = "|".join([*billing.revisions(db, order), *(f"{g.id}:{g.price_pence}" for g in order.items)])
    return hashlib.sha256(shown.encode()).hexdigest()[:16]


def make_link(db: Session, order: Order) -> str:
    now = datetime.now(timezone.utc)
    token = jwt.encode({"typ": TYP, "sub": str(order.id), "v": fingerprint(db, order), "iat": now,
                        "exp": now + timedelta(days=DAYS)}, get_settings().secret_key, algorithm="HS256")
    return f"{get_settings().site_url}/quote/{token}/"


def order_for(db: Session, token: str) -> tuple[Order, bool]:
    """The order a link is for, and whether the link still shows the order as it is now."""
    try:
        claims = jwt.decode(token, get_settings().secret_key, algorithms=["HS256"], options={"require": ["exp", "sub"]})
    except jwt.ExpiredSignatureError:
        raise HTTPException(410, "This link has expired. Reply to our email, or call us, and we'll send a new one.")
    except jwt.PyJWTError:
        raise HTTPException(404, "This link isn't valid.")
    if claims.get("typ") != TYP:
        raise HTTPException(404, "This link isn't valid.")
    order = db.get(Order, int(claims["sub"]))
    if not order:
        raise HTTPException(404, "This link isn't valid.")
    current = order.status == OrderStatus.awaiting_customer_call and claims.get("v") == fingerprint(db, order)
    return order, current


def summary(db: Session, order: Order) -> dict:
    """What the page and the email show: the changes, the reviewed pieces, the total and what happens to the card."""
    from app.services import billing, delivery, documents
    delivery.settle(db, order)  # the charge follows the reviewed order, as when it's settled
    db.flush()
    lines, total, _ = documents.order_lines(order)
    paid, _ = documents.settlement(order)
    balance = order.balance_pence
    return {"changes": billing.revisions(db, order), "lines": lines, "total": total, "paid": paid, "balance": balance}


def send(db: Session, order: Order, staff_name: str, staff_id: int | None) -> str:
    """Email the client the link. Returns the link (staff can also copy it into a text message)."""
    from app.services import letters, orders as order_svc
    if order.status != OrderStatus.awaiting_customer_call:
        raise HTTPException(409, "Only an order waiting for the client's agreement can be sent for approval.")
    if not order.client.email:
        raise HTTPException(409, "This client has no email address. Call them instead.")
    s = summary(db, order)
    url = make_link(db, order)
    money = billing_line(s["balance"])
    rows = [(f"{line['what']}", documents_money(line["amount_pence"])) for line in s["lines"]]
    rows.append(("Order total", documents_money(s["total"])))
    letters.send(order.client.email, f"Please approve the price for order {order.ref}", order.client.first_name, [
        f"Our atelier has checked your pieces for order {order.ref}. Before we clean anything, please check the "
        "price and approve it.",
        "What needs your OK: " + "; ".join(s["changes"]) + ".",
        letters.Table(rows),
        money,
        letters.Button("Approve or decline", url),
        "If you decline, we won't clean those pieces and we'll be in touch about returning them.",
    ])
    order.call_notes = (order.call_notes + "\n" if order.call_notes else "") + f"Approval link emailed ({staff_name})"
    order_svc.log(db, order, SENT, f"Approval link emailed to {order.client.email}", staff_id, visible=False)
    return url


def documents_money(pence: int) -> str:
    from app.services.documents import money
    return money(pence)


def billing_line(balance: int) -> str:
    if balance > 0:
        return f"Once you approve, we'll charge {documents_money(balance)} to your saved card."
    if balance < 0:
        return f"Once you approve, we'll credit {documents_money(-balance)} to your LAVE account."
    return "Once you approve, there's nothing more to pay."


def approve(db: Session, order: Order) -> dict:
    """The client said yes: settle as after a call, and move the order on to cleaning."""
    from app.services import billing, notices, orders as order_svc
    order.call_notes = (order.call_notes + "\n" if order.call_notes else "") + "Approved by the client (link)"
    order_svc.advance(db, order, OrderStatus.inspected, None, "Approved by the client by link")
    order_svc.log(db, order, APPROVED, "The client approved the price by link", visible=False)
    result = billing.settle(db, order, None)
    db.commit()
    if not notices.receipt(db, order):
        notices.items_counted(order)
    return result


def decline(db: Session, order: Order, reason: str) -> None:
    """The client said no: the order stays on hold for staff, with their reason."""
    from app.services import orders as order_svc
    reason = " ".join(reason.split())[:500]
    order.call_notes = (order.call_notes + "\n" if order.call_notes else "") + \
        f"Declined by the client (link){': ' + reason if reason else ''}. Call them or return the pieces uncleaned."
    order_svc.log(db, order, DECLINED, reason or "The client declined the price by link", visible=False)
    db.commit()


def answered(order: Order) -> str:
    """APPROVED or DECLINED if the client has already answered by link (the latest answer), else ""."""
    for e in sorted(order.events, key=lambda e: e.at or datetime.min, reverse=True):
        if e.status in (APPROVED, DECLINED):
            return e.status
    return ""
