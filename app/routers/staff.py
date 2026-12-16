"""Endpoints for the staff dashboard."""
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app import serializers as ser
from app.auth import (
    STAFF_COOKIE,
    current_staff,
    find_staff_by_email,
    hash_password,
    issue_staff_token,
    require_role,
    verify_password,
)
from app.config import get_settings
from app.db import get_db
from app.models import (
    Address,
    AtelierLocation,
    Booking,
    BookingKind,
    BookingMode,
    BookingStatus,
    Client,
    Garment,
    ItemStatus,
    Order,
    OrderStatus,
    PaymentStatus,
    Service,
    SlotBlackout,
    SlotTemplate,
    StaffRole,
    StaffUser,
    VaultItem,
    VaultStatus,
    WindowType,
)
from app.schemas import (
    AddressIn,
    BlackoutIn,
    BookingPatch,
    BookingRequest,
    ClientCreate,
    ClientPatch,
    GarmentIn,
    GarmentPatch,
    InvoiceIn,
    ManualPayment,
    OrderPatch,
    OrderStatusChange,
    ServiceIn,
    ServicePatch,
    SlotChoice,
    SlotTemplateIn,
    SlotTemplatePatch,
    StaffCreate,
    StaffForgot,
    StaffLogin,
    StaffPatch,
    StaffReset,
    TwoStepCode,
    VaultPatch,
    WalkInOrder,
)
from app.services import orders as order_svc
from app.services import payments
from app.services import wardrobe as wardrobe_svc
from app.services.clock import local_now

router = APIRouter(prefix="/api/staff", tags=["staff"])
admin_only = require_role(StaffRole.admin)
ops = require_role(StaffRole.admin, StaffRole.operator)
anyone = Depends(current_staff)


# Auth

LOGIN_TRIES, LOGIN_WINDOW = 10, 15 * 60  # wrong passwords or codes per IP address before a 15-minute pause


def _signed_in(response: Response, staff: StaffUser, limited: bool = False) -> dict:
    token = issue_staff_token(staff, limited)
    response.set_cookie(STAFF_COOKIE, token, httponly=True, samesite="strict", secure=not get_settings().is_dev,
                        max_age=get_settings().staff_session_hours * 3600, path="/")
    return {"staff": ser.staff(staff), "token": token, "setup_two_step": limited}


def _too_many(request: Request) -> str:
    from app.services import accounts
    key = f"staff-login-fail:{request.client.host if request.client else 'unknown'}"
    if accounts.blocked(key, LOGIN_TRIES, LOGIN_WINDOW):
        raise HTTPException(429, "Too many attempts. Wait 15 minutes, then try again.")
    return key


@router.post("/auth/login")
def login(body: StaffLogin, request: Request, response: Response, db: Session = Depends(get_db)):
    """Password first. With two-step sign-in on, the answer is a short-lived pass for the code step instead."""
    from app.services import accounts, two_step
    key = _too_many(request)
    staff = find_staff_by_email(db, body.email)
    if not staff or not staff.active or not verify_password(body.password, staff.password_hash):
        accounts.allow(key, LOGIN_TRIES, LOGIN_WINDOW)
        raise HTTPException(401, "Email or password is incorrect.")
    if staff.totp_enabled_at:
        from app.auth import issue_staff_pending
        return {"two_step": True, "pending": issue_staff_pending(staff)}
    return _signed_in(response, staff, limited=two_step.required(db))


@router.post("/auth/login/code")
def login_code(body: TwoStepCode, request: Request, response: Response, db: Session = Depends(get_db)):
    """The code from the authenticator app (or a recovery code), after the password."""
    from app.auth import staff_from_pending
    from app.services import accounts, two_step
    key = _too_many(request)
    staff = staff_from_pending(db, body.pending)
    if not staff:
        raise HTTPException(401, "That took too long. Sign in again.")
    if not two_step.check(staff, body.code):
        accounts.allow(key, LOGIN_TRIES, LOGIN_WINDOW)
        raise HTTPException(401, "That code didn't match. Try the newest code in your app, or a recovery code.")
    db.commit()
    return _signed_in(response, staff)


@router.post("/auth/two-step/setup")
def two_step_setup(staff: StaffUser = anyone, db: Session = Depends(get_db)):
    """Start (or restart) setting up two-step sign-in: a QR code to scan with an authenticator app."""
    from app.services import two_step
    if staff.totp_enabled_at:
        raise HTTPException(409, "Two-step sign-in is already on. Turn it off first to move it to a new phone.")
    out = two_step.start(staff)
    db.commit()
    return out


@router.post("/auth/two-step/enable")
def two_step_enable(body: TwoStepCode, response: Response, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    """Confirm with a code from the app. Returns the recovery codes, shown once."""
    from app.services import two_step
    codes = two_step.enable(staff, body.code)
    db.commit()
    return {**_signed_in(response, staff), "recovery_codes": codes}


@router.post("/auth/two-step/off")
def two_step_off(body: TwoStepCode, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    from app.services import two_step
    if two_step.required(db):
        raise HTTPException(409, "Two-step sign-in is required for everyone. To move it to a new phone, ask an admin to reset it.")
    if not two_step.check(staff, body.code):
        raise HTTPException(400, "That code didn't match.")
    two_step.turn_off(staff)
    db.commit()
    return ser.staff(staff)


@router.post("/team/{staff_id}/two-step/reset")
def two_step_reset(staff_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """For someone who has lost their phone and recovery codes: they set it up again at their next sign-in."""
    from app.services import two_step
    who = db.get(StaffUser, staff_id)
    if not who:
        raise HTTPException(404, "Team member not found.")
    two_step.turn_off(who)
    db.commit()
    return ser.staff(who)


@router.put("/team/two-step-required")
def two_step_require(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import two_step
    if body.get("on") and not staff.totp_enabled_at:
        raise HTTPException(409, "Turn on two-step sign-in for yourself first, so you can't lock yourself out.")
    two_step.set_required(db, bool(body.get("on")))
    db.commit()
    return {"required": two_step.required(db)}


@router.post("/auth/forgot")
def forgot_password(body: StaffForgot, request: Request, db: Session = Depends(get_db)):
    """Email a one-hour reset link. Always answers the same way, so it can't be used to discover staff emails."""
    from app.auth import issue_staff_reset_token
    from app.services import accounts, mailer
    ip = request.client.host if request.client else "unknown"
    if accounts.allow(f"staff-forgot:{ip}", limit=5, window_seconds=3600):
        staff = find_staff_by_email(db, body.email)
        if staff and staff.active:
            link = f"{get_settings().site_url.rstrip('/')}/admin#/reset/{issue_staff_reset_token(staff)}"
            mailer.send(staff.email, "Reset your LAVE OS password",
                        f"Hello {staff.name},\n\nSomeone asked to reset the password for your LAVE OS account. "
                        f"If it was you, choose a new password here within the next hour:\n\n{link}\n\n"
                        f"If it wasn't you, ignore this email; your password hasn't changed.\n\nLAVE")
    return {"ok": True}


@router.post("/auth/reset")
def reset_password(body: StaffReset, db: Session = Depends(get_db)):
    from app.auth import hash_password, staff_from_reset_token
    staff = staff_from_reset_token(db, body.token)
    if not staff:
        raise HTTPException(400, "This reset link has expired or has already been used. Ask for a new one.")
    staff.password_hash = hash_password(body.password)
    db.commit()
    return {"ok": True, "email": staff.email}


@router.post("/auth/logout", status_code=204)
def logout(response: Response):
    response.delete_cookie(STAFF_COOKIE, path="/")


@router.get("/me")
def whoami(staff: StaffUser = anyone, db: Session = Depends(get_db)):
    from app.services import two_step
    return {**ser.staff(staff), "two_step_required": two_step.required(db),
            "setup_two_step": getattr(staff, "session_limited", False)}


# Day board

def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min)
    return start, start + timedelta(days=1)


@router.get("/dashboard")
def dashboard(day: date | None = None, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    day = day or local_now().date()
    start, end = _day_bounds(day)
    bookings = db.scalars(select(Booking).where(Booking.starts_at >= start, Booking.starts_at < end,
                                                Booking.status != BookingStatus.cancelled).order_by(Booking.starts_at)).all()
    if staff.role == StaffRole.driver:
        bookings = [b for b in bookings if b.driver_id in (None, staff.id)]
    counts = dict(db.execute(select(Order.status, func.count()).where(Order.status.not_in([OrderStatus.delivered, OrderStatus.cancelled]))
                             .group_by(Order.status)).all())
    retrievals = db.scalar(select(func.count()).select_from(VaultItem).where(VaultItem.status == VaultStatus.retrieval_requested))
    from app.services import needs_you, partner_batches, route_advice
    unpaid_ready = db.scalar(select(func.count()).select_from(Order).where(Order.status == OrderStatus.ready,
                                                                           Order.payment_status.not_in([PaymentStatus.paid, PaymentStatus.waived])))
    return {
        "day": day.isoformat(),
        "collections": [ser.booking(b, True) for b in bookings if b.kind == BookingKind.collection],
        "deliveries": [ser.booking(b, True) for b in bookings if b.kind == BookingKind.delivery],
        "pipeline": {s.value: counts.get(s, 0) for s in OrderStatus if s not in (OrderStatus.delivered, OrderStatus.cancelled)},
        "vault_retrievals": retrievals,
        "ready_unpaid": unpaid_ready,
        "partners": partner_batches.due(db, day) if staff.role != StaffRole.driver else None,
        "needs_you": needs_you.lines(db, local_now().date(), staff.role == StaffRole.admin) if staff.role != StaffRole.driver else [],
        "route_advice": route_advice.suggestions(db) if staff.role != StaffRole.driver else [],
        "drivers": [ser.staff(s) for s in db.scalars(select(StaffUser).where(StaffUser.role == StaffRole.driver, StaffUser.active.is_(True)))],
    }


@router.patch("/bookings/{booking_id}")
def patch_booking(booking_id: int, body: BookingPatch, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    b = db.get(Booking, booking_id)
    if not b:
        raise HTTPException(404, "Booking not found.")
    if staff.role == StaffRole.driver and (body.driver_id not in (None, staff.id) or (b.driver_id not in (None, staff.id))):
        raise HTTPException(403, "Drivers can only update their own runs.")
    data = body.model_dump(exclude_unset=True)
    was = b.status
    for k, v in data.items():
        setattr(b, k, v)
    # Missed visits (Terms, 10): the first on an order is rebooked free; each after that adds the charge.
    missed_fee = None
    if body.status == BookingStatus.missed and was != BookingStatus.missed:
        from app.services import bookings as bookings_svc
        missed_fee = bookings_svc.record_missed(db, b, staff.id)
    elif was == BookingStatus.missed and body.status in (BookingStatus.completed, BookingStatus.en_route, BookingStatus.scheduled):
        from app.services import bookings as bookings_svc
        bookings_svc.undo_missed(db, b, staff.id)
    # A completed collection means the bag is in our hands.
    if body.status == BookingStatus.completed and b.kind == BookingKind.collection and b.order \
            and b.order.status == OrderStatus.awaiting_collection:
        order_svc.advance(db, b.order, OrderStatus.collected, staff.id)
    if body.status == BookingStatus.completed and b.kind == BookingKind.delivery:
        if b.order and b.order.status in (OrderStatus.ready, OrderStatus.out_for_delivery):
            order_svc.advance(db, b.order, OrderStatus.delivered, staff.id)
        for v in db.scalars(select(VaultItem).where(VaultItem.retrieval_booking_id == b.id)):
            v.status = VaultStatus.retrieved
            v.retrieved_at = local_now()
    db.commit()
    if body.status == BookingStatus.en_route:
        from app.services import notices
        notices.driver_on_the_way(db, b)  # by text, or email if we can't text
    if missed_fee is not None and b.order:
        from app.services import billing, notices
        if missed_fee and b.order.payment_status == PaymentStatus.paid:
            billing.settle(db, b.order, staff.id)  # already settled after review: charge the saved card now
            db.commit()
        notices.visit_missed(b, missed_fee)
    if body.status in (BookingStatus.completed, BookingStatus.missed) and was != body.status:
        from app.services import route_plan
        route_plan.after_stop(db, b)  # the customer two stops on: "your driver is two stops away"
    return ser.booking(b, True)


# Orders

def _order(db: Session, order_id: int) -> Order:
    o = db.get(Order, order_id)
    if not o:
        raise HTTPException(404, "Order not found.")
    return o


@router.get("/orders")
def list_orders(status: OrderStatus | None = None, q: str | None = None, active: bool = False,
                limit: int = Query(100, le=500), staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    query = select(Order).join(Client)
    if status:
        query = query.where(Order.status == status)
    elif active:
        query = query.where(Order.status.not_in([OrderStatus.delivered, OrderStatus.cancelled]))
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(Order.ref.ilike(like), Client.email.ilike(like), Client.first_name.ilike(like),
                                Client.last_name.ilike(like)))
    rows = db.scalars(query.order_by(Order.created_at.desc()).limit(limit))
    return [ser.order(o, staff_view=True) for o in rows]


@router.post("/orders", status_code=201)
def walk_in(body: WalkInOrder, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Order for a client who brought items to the counter without booking."""
    client = db.get(Client, body.client_id)
    if not client:
        raise HTTPException(404, "Client not found.")
    o = Order(client_id=client.id, client_notes=body.client_notes, status=OrderStatus.collected)
    db.add(o)
    db.flush()
    order_svc.log(db, o, OrderStatus.collected.value, "Received at the atelier", staff.id)
    db.commit()
    return ser.order(o, staff_view=True, detail=True)


@router.get("/orders/{order_id}")
def get_order(order_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    o = _order(db, order_id)
    out = ser.order(o, staff_view=True, detail=True)
    # The client's Wardrobe, so intake can link a garment to a piece cleaned before.
    out["client_wardrobe"] = [{"id": w["id"], "title": w["title"], "service_id": (w["service"] or {}).get("id")}
                              for w in wardrobe_svc.for_client(db, o.client, include_hidden=True)]
    requested = wardrobe_svc.owned(db, o.client_id, o.requested_wardrobe or [])
    out["requested_wardrobe"] = [{"id": w.id, "title": " ".join(p for p in [w.colour, w.brand, w.name] if p)} for w in requested]
    return out


@router.get("/orders/{order_id}/quote-photos/{index}")
def quote_photo(order_id: int, index: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """A photo the client added to the piece they want quoted (services/quote_notes.py)."""
    from fastapi.responses import FileResponse
    from app.services import quote_notes
    name = quote_notes.order_photo(_order(db, order_id), index)
    return FileResponse(quote_notes.photo_path(name), headers={"Cache-Control": "private, max-age=86400"})


@router.patch("/orders/{order_id}")
def patch_order(order_id: int, body: OrderPatch, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    o = _order(db, order_id)
    if o.payment_status == PaymentStatus.paid and (body.fees_pence is not None or body.discount_pence is not None
                                                     or body.minimum_pence is not None):
        raise HTTPException(409, "This order is paid; its total can't change. Refund in Stripe instead.")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(o, k, v)
    if body.fees_pence is not None:
        # Set by hand: the automatic collection & delivery charge leaves it alone from now on.
        o.delivery_basis = {**(o.delivery_basis or {}), "manual": True}
    db.commit()
    return ser.order(o, staff_view=True, detail=True)


@router.post("/orders/{order_id}/status")
def change_status(order_id: int, body: OrderStatusChange, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Marking an order inspected is the review: if anything differs from the booking it waits for a call to the client
    ("Awaiting customer call"); otherwise, or once the call is recorded, the difference is charged or credited."""
    from app.services import billing, notices
    o = _order(db, order_id)
    result = {}
    if body.status == OrderStatus.inspected:
        if o.status == OrderStatus.awaiting_customer_call:
            if not body.note.strip():
                raise HTTPException(400, "Note what you agreed with the client on the call.")
            o.call_notes = (o.call_notes + "\n" if o.call_notes else "") + f"Agreed ({staff.name}): {body.note.strip()}"
        elif (changes := billing.revisions(db, o)):
            order_svc.advance(db, o, OrderStatus.awaiting_customer_call, staff.id, "; ".join(changes))
            o.call_notes = (o.call_notes + "\n" if o.call_notes else "") + "To agree: " + "; ".join(changes)
            db.commit()
            return {**ser.order(o, staff_view=True, detail=True), "review": {"on_hold": True, "changes": changes}}
    order_svc.advance(db, o, body.status, staff.id, body.note)
    if body.status == OrderStatus.inspected:
        result = billing.settle(db, o, staff.id)
    db.commit()
    if body.status == OrderStatus.inspected:
        if not notices.receipt(db, o):
            notices.items_counted(o)
    if body.status == OrderStatus.ready:
        notices.order_ready(db, o)
    return {**ser.order(o, staff_view=True, detail=True), "review": result}


@router.post("/orders/{order_id}/approval-link")
def send_approval_link(order_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Email the client a link to approve or decline the changed order, instead of calling (services/quote_approval.py)."""
    from app.services import quote_approval
    o = _order(db, order_id)
    url = quote_approval.send(db, o, staff.name, staff.id)
    db.commit()
    return {**ser.order(o, staff_view=True, detail=True), "approval_url": url}


@router.post("/orders/{order_id}/charge")
def charge(order_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.services import notices
    o = _order(db, order_id)
    payments.charge_order(db, o, staff.id)
    notices.receipt(db, o)
    return ser.order(o, staff_view=True, detail=True)


@router.post("/orders/{order_id}/payment")
def manual_payment(order_id: int, body: ManualPayment, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """Record payment taken outside Stripe (e.g. at the counter), or waive it."""
    if body.status not in (PaymentStatus.paid, PaymentStatus.waived):
        raise HTTPException(400, "Record a payment as paid or waived.")
    o = _order(db, order_id)
    o.payment_status = body.status
    if body.status == PaymentStatus.paid:
        o.paid_at = local_now()
    order_svc.log(db, o, "payment", f"{body.status.value.capitalize()} by {staff.name}. {body.note}".strip(), staff.id, visible=False)
    db.commit()
    return ser.order(o, staff_view=True, detail=True)


@router.get("/orders/{order_id}/delete-check")
def order_delete_check(order_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    o = _order(db, order_id)
    return {"blockers": order_svc.delete_blockers(db, o), "garments": len(o.items), "bookings": len(o.bookings)}


@router.post("/orders/{order_id}/delete")
def delete_order(order_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """Admin only: remove an order made by mistake, with its garments, bookings and history, keeping a short record
    of what it was and why (Orders → Deleted orders). Not once money has changed hands: those stay for the accounts."""
    reason = str(body.get("reason") or "").strip()
    if len(reason) < 3:
        raise HTTPException(400, "Say briefly why the order is being deleted, for the record.")
    o = _order(db, order_id)
    if problems := order_svc.delete_blockers(db, o):
        raise HTTPException(409, "This order can't be deleted: " + "; ".join(problems) + ".")
    ref, client_id = o.ref, o.client_id
    order_svc.delete(db, o, staff.name, reason)
    db.commit()
    return {"deleted": ref, "client_id": client_id}


# Receipts and invoices (services/documents.py)

def _pdf(data: bytes, filename: str) -> Response:
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{filename}"',
                                                                 "Cache-Control": "no-store"})


@router.get("/orders/{order_id}/receipt.pdf")
def order_receipt(order_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.services import documents
    o = _order(db, order_id)
    try:
        return _pdf(documents.receipt_pdf(o), f"LAVE-receipt-{o.ref}.pdf")
    except documents.DocumentError as e:
        raise HTTPException(409, str(e))


@router.get("/orders/{order_id}/invoices")
def order_invoices(order_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.models import Invoice
    from app.services import documents
    o = _order(db, order_id)
    rows = db.scalars(select(Invoice).where(Invoice.order_id == o.id).order_by(Invoice.id.desc()))
    return {"invoices": [documents.invoice_row(i) for i in rows], "bill_to": documents.bill_to_suggestion(db, o),
            "terms_days": documents.invoice_settings(db)["terms_days"], "terms": documents.TERMS}


@router.post("/orders/{order_id}/invoices", status_code=201)
def create_invoice(order_id: int, body: InvoiceIn, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import documents
    o = _order(db, order_id)
    try:
        inv = documents.issue_invoice(db, o, company=body.company, contact_name=body.contact_name, address=body.address,
                                      email=body.email or "", po_ref=body.po_ref, terms_days=body.terms_days,
                                      note=body.note, by=staff.name)
    except documents.DocumentError as e:
        raise HTTPException(400, str(e))
    order_svc.log(db, o, "invoice", f"Invoice {inv.number} issued by {staff.name}.", staff.id, visible=False)
    db.commit()
    sent = None
    if body.send:
        sent = documents.send_invoice(db, inv)
        db.commit()
    return {**documents.invoice_row(inv), "emailed": sent}


def _invoice(db: Session, invoice_id: int):
    from app.models import Invoice
    inv = db.get(Invoice, invoice_id)
    if not inv:
        raise HTTPException(404, "Invoice not found.")
    return inv


@router.get("/invoices/{invoice_id}.pdf")
def invoice_download(invoice_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.services import documents
    inv = _invoice(db, invoice_id)
    return _pdf(documents.invoice_pdf(db, inv), f"LAVE-{inv.number}.pdf")


@router.post("/invoices/{invoice_id}/send")
def invoice_send(invoice_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import documents
    inv = _invoice(db, invoice_id)
    try:
        sent = documents.send_invoice(db, inv)
    except documents.DocumentError as e:
        raise HTTPException(400, str(e))
    # On a developer's machine there's no mail server: the email is only logged, which is fine.
    if not sent and not get_settings().is_dev:
        raise HTTPException(502, "The email couldn't be sent. Check Settings → Email, then try again.")
    db.commit()
    return documents.invoice_row(inv)


@router.post("/invoices/{invoice_id}/void")
def invoice_void(invoice_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """A wrong invoice isn't deleted: it's marked void (with why), and a new one can be issued."""
    from app.services import documents
    reason = str(body.get("reason") or "").strip()
    if len(reason) < 3:
        raise HTTPException(400, "Say briefly why the invoice is void, for the record.")
    inv = _invoice(db, invoice_id)
    if inv.voided_at:
        raise HTTPException(409, "This invoice is already void.")
    inv.voided_at, inv.void_reason = local_now(), reason[:300]
    if inv.order_id and (o := db.get(Order, inv.order_id)):
        order_svc.log(db, o, "invoice", f"Invoice {inv.number} voided by {staff.name}: {reason}", staff.id, visible=False)
    db.commit()
    return documents.invoice_row(inv)


@router.get("/deleted-orders")
def deleted_orders(staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.models import DeletedOrder
    rows = db.scalars(select(DeletedOrder).order_by(DeletedOrder.id.desc()).limit(200))
    return [{"ref": d.ref, "client_id": d.client_id, "summary": d.summary, "total_pence": d.total_pence,
             "order_created_at": ser.iso(d.order_created_at), "reason": d.reason, "deleted_by": d.deleted_by,
             "deleted_at": ser.iso(d.deleted_at)} for d in rows]


EDITABLE_ITEM_ORDER_STATES = {OrderStatus.collected, OrderStatus.inspected, OrderStatus.in_care, OrderStatus.quality_check}


@router.post("/orders/{order_id}/items", status_code=201)
def add_item(order_id: int, body: GarmentIn, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    o = _order(db, order_id)
    if o.status not in EDITABLE_ITEM_ORDER_STATES:
        raise HTTPException(409, "Garments can only be added between collection and quality check.")
    if o.payment_status == PaymentStatus.paid:
        raise HTTPException(409, "This order is paid; start a new order for extra items.")
    data = body.model_dump(exclude={"wardrobe_item_id"})
    if data["price_pence"] is None:
        svc = db.get(Service, body.service_id) if body.service_id else None
        data["price_pence"] = svc.price_pence if svc else 0
    g = Garment(order_id=o.id, tag_code=order_svc.next_tag_code(o), **data)
    db.add(g)
    db.flush()
    from app.services import allowance
    allowance.apply(db, o, g)
    wardrobe_svc.link_garment(db, o, g, body.wardrobe_item_id)
    order_svc.log(db, o, "item_added", f"{g.tag_code} {g.description}", staff.id, garment_id=g.id, visible=False)
    db.commit()
    db.refresh(o)
    return ser.order(o, staff_view=True, detail=True)


def _garment(db: Session, garment_id: int) -> Garment:
    g = db.get(Garment, garment_id)
    if not g:
        raise HTTPException(404, "Garment not found.")
    return g


@router.patch("/items/{garment_id}")
def patch_item(garment_id: int, body: GarmentPatch, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    g = _garment(db, garment_id)
    if g.order.payment_status == PaymentStatus.paid and body.price_pence is not None and body.price_pence != g.price_pence:
        raise HTTPException(409, "This order is paid; prices can't change.")
    changes = body.model_dump(exclude_unset=True)
    service_changed = "service_id" in changes and changes["service_id"] != g.service_id
    for k, v in changes.items():
        setattr(g, k, v)
    if "price_pence" in changes:
        # A price typed by hand is what the member pays; the allowance no longer applies to it.
        g.allowance_kind, g.allowance_pence = "", 0
    if service_changed and g.order.payment_status != PaymentStatus.paid:
        from app.services import allowance
        db.flush()
        db.refresh(g)
        if "price_pence" not in changes and g.service:
            g.allowance_kind, g.allowance_pence = "", 0
            g.price_pence = g.service.price_pence
        allowance.apply(db, g.order, g)
    db.commit()
    return ser.order(g.order, staff_view=True, detail=True)


@router.delete("/items/{garment_id}")
def delete_item(garment_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    g = _garment(db, garment_id)
    o = g.order
    if o.status not in (OrderStatus.collected, OrderStatus.inspected) or o.payment_status == PaymentStatus.paid:
        raise HTTPException(409, "Garments can only be removed before care starts on an unpaid order.")
    order_svc.log(db, o, "item_removed", f"{g.tag_code} {g.description}", staff.id, visible=False)
    db.delete(g)
    db.commit()
    db.refresh(o)
    return ser.order(o, staff_view=True, detail=True)


@router.get("/tags/{code}")
def lookup_tag(code: str, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    """Scan a tag: find the garment and its order, or the Vault item."""
    code = code.strip().upper()
    g = db.scalar(select(Garment).where(Garment.tag_code == code))
    v = db.scalar(select(VaultItem).where(VaultItem.tag_code == code))
    if not g and not v:
        raise HTTPException(404, f"No item with tag {code}.")
    from app.services import partner_batches, tracking
    return {
        "garment": ser.garment(g) if g else None,
        "order": ser.order(g.order, staff_view=True) if g else None,
        "vault_item": ser.vault_item(v, True) if v else None,
        "piece": tracking.piece(db, g) if g else None,
        "partner": partner_batches.for_garment(db, g) if g else None,
    }


# Following each piece: scans, photos, tag sheets, turnaround (services/tracking.py)

@router.post("/items/{garment_id}/move")
def move_item(garment_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """A scan moves a piece one stage on; undo (or back to care) moves it one stage back."""
    from app.services import tracking
    g = _garment(db, garment_id)
    try:
        to = ItemStatus(str(body.get("to") or ""))
    except ValueError:
        raise HTTPException(400, "Say which stage to move the piece to.")
    tracking.move(db, g, to, staff.id, staff.name)
    from app.services import partner_batches
    partner_batches.follow_move(db, g, to)
    db.commit()
    return tracking.piece(db, g)


@router.post("/items/{garment_id}/photos", status_code=201)
def add_item_photo(garment_id: int, photo: UploadFile = File(...), staff: StaffUser = anyone,
                   db: Session = Depends(get_db)):
    from app.services import tracking
    g = _garment(db, garment_id)
    tracking.add_photo(db, g, photo.file.read(tracking.MAX_PHOTO + 1), staff.name, staff.id)
    db.commit()
    return tracking.piece(db, g)


@router.get("/garment-photos/{photo_id}")
def item_photo(photo_id: int, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    from fastapi.responses import FileResponse
    from app.models import GarmentPhoto
    from app.services import tracking
    p = db.get(GarmentPhoto, photo_id)
    if not p:
        raise HTTPException(404, "Photo not found.")
    return FileResponse(tracking.photo_file(p), headers={"Cache-Control": "private, max-age=86400"})


@router.delete("/garment-photos/{photo_id}")
def delete_item_photo(photo_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.models import GarmentPhoto
    p = db.get(GarmentPhoto, photo_id)
    if not p:
        raise HTTPException(404, "Photo not found.")
    g = p.garment_id
    db.delete(p)
    order_svc.log(db, _garment(db, g).order, "item_photo_removed", f"Photo removed by {staff.name}", staff.id,
                  garment_id=g, visible=False)
    db.commit()
    return {"removed": photo_id}


@router.get("/orders/{order_id}/tags")
def order_tags(order_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """What each printed tag shows: a QR code, the tag, "1 of 3", the piece and its care. No client name."""
    from app.services import tracking
    o = _order(db, order_id)
    return [{"tag_code": g.tag_code, "number": i + 1, "of": len(o.items), "order_ref": o.ref,
             "description": " ".join(x for x in (g.colour, g.description) if x), "service": g.service.name if g.service else "",
             "vault": g.send_to_vault, "qr_svg": tracking.qr_svg(g.tag_code)} for i, g in enumerate(o.items)]


@router.get("/turnaround")
def turnaround(days: int = Query(30, ge=1, le=365), staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.services import tracking
    return tracking.turnaround(db, days)


# Clients

def _unconfirmed():
    """Signed up on the website but never confirmed their email: mostly bots using other people's addresses."""
    return (Client.password_hash.is_not(None)) & (Client.email_verified_at.is_(None))


@router.get("/clients/unconfirmed")
def unconfirmed_signups(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    return {"count": db.scalar(select(func.count()).select_from(Client).where(_unconfirmed())) or 0}


@router.post("/clients/remove-unconfirmed")
def remove_unconfirmed(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """Delete website sign-ups that never confirmed their email, are older than `days` (default 2) and have
    nothing attached: no orders, bookings, membership, addresses or credit."""
    from datetime import timedelta
    from app.models import Address, ClientCredit, LoginToken, Membership
    cutoff = local_now() - timedelta(days=max(1, int(body.get("days") or 2)))
    removed = 0
    for c in db.scalars(select(Client).where(_unconfirmed(), Client.created_at < cutoff)).all():
        attached = any(db.scalar(select(func.count()).select_from(m).where(m.client_id == c.id))
                       for m in (Order, Booking, Membership, Address, ClientCredit))
        if attached:
            continue
        db.execute(delete(LoginToken).where(LoginToken.client_id == c.id))
        db.delete(c)
        removed += 1
    db.commit()
    return {"removed": removed}


@router.post("/clients/{client_id}/confirmation-link")
def resend_confirmation(client_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Email a website sign-up a fresh link to confirm their email, e.g. when the first one went to junk."""
    from app.services import accounts
    c = db.get(Client, client_id)
    if not c or c.deleted_at:
        raise HTTPException(404, "Client not found.")
    if not accounts.awaiting_confirmation(c):
        raise HTTPException(400, "This client's email is already confirmed.")
    # On a developer's machine there's no mail server: the email is only logged, which is fine.
    if not accounts.resend_confirmation(db, c) and not get_settings().is_dev:
        raise HTTPException(502, "The email couldn't be sent. Check Settings → Email, then try again.")
    return {"sent_to": c.email}


@router.get("/clients/deleted")
def deleted_clients(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """How many clients were deleted (anonymised). They're archived: hidden from the clients list unless asked for."""
    return {"count": db.scalar(select(func.count()).select_from(Client).where(Client.deleted_at.is_not(None))) or 0}


@router.get("/clients")
def list_clients(q: str | None = None, unconfirmed: bool = False, deleted: bool = False,
                 staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Existing clients, newest first. Deleted clients are archived: `deleted=true` lists only them instead."""
    if deleted:
        query = select(Client).where(Client.deleted_at.is_not(None))
    else:
        query = select(Client).where(Client.deleted_at.is_(None))
        if not unconfirmed:
            query = query.where(~_unconfirmed())
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(Client.email.ilike(like), Client.first_name.ilike(like), Client.last_name.ilike(like),
                                Client.phone.ilike(like)))
    rows = db.scalars(query.order_by(Client.created_at.desc()).limit(100))
    return [ser.client(c, staff_view=True) for c in rows]


@router.post("/clients", status_code=201)
def create_client(body: ClientCreate, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    email = body.email.lower()
    if db.scalar(select(Client).where(Client.email == email)):
        raise HTTPException(409, "A client with this email already exists.")
    c = Client(email=email, first_name=body.first_name, last_name=body.last_name, phone=body.phone)
    db.add(c)
    db.commit()
    return ser.client(c, staff_view=True)


@router.get("/clients/{client_id}")
def get_client(client_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found.")
    orders = db.scalars(select(Order).where(Order.client_id == c.id).order_by(Order.created_at.desc()).limit(50))
    vault = db.scalars(select(VaultItem).where(VaultItem.client_id == c.id).order_by(VaultItem.stored_at.desc()))
    lifetime = db.scalar(select(func.count()).select_from(Order).where(Order.client_id == c.id, Order.payment_status == PaymentStatus.paid))
    return {**ser.client(c, staff_view=True),
            "orders": [ser.order(o, staff_view=True) for o in orders],
            "vault": [ser.vault_item(v, True) for v in vault],
            "paid_orders": lifetime,
            **_client_events(db, c)}


def _client_events(db: Session, c: Client) -> dict:
    """Every LAVE Experience the client reserved, newest first, with whether they came."""
    from app.models import EventReservation
    from app.services import experiences as exp
    rows = db.scalars(select(EventReservation).join(Post, Post.id == EventReservation.post_id)
                      .where(EventReservation.client_id == c.id)
                      .order_by(Post.event_starts_at.desc().nulls_last(), EventReservation.created_at.desc())).all()
    return {"events_attended": sum(1 for r in rows if r.attended is True),
            "events_missed": sum(1 for r in rows if r.attended is False),
            "events": [{"reservation_id": r.id, "post_id": r.post_id, "title": r.post.title,
                        "starts_at": ser.iso(r.post.event_starts_at), "places": r.places, "status": r.status,
                        "attended": r.attended, "walk_in": bool(r.walk_in), "label": exp.attendance_label(r)}
                       for r in rows]}


@router.patch("/clients/{client_id}")
def patch_client(client_id: int, body: ClientPatch, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found.")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(c, k, v)
    db.commit()
    return ser.client(c, staff_view=True)


@router.get("/clients/{client_id}/delete-check")
def client_delete_check(client_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import privacy
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found.")
    return {"blockers": privacy.blockers(db, c)}


@router.delete("/clients/{client_id}")
def delete_client(client_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """Admin only: remove everything that identifies the client, keeping order and payment records (UK GDPR)."""
    from app.services import privacy
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found.")
    privacy.erase(db, c, staff.name)
    db.commit()
    return ser.client(c, staff_view=True)


@router.post("/clients/{client_id}/addresses", status_code=201)
def add_client_address(client_id: int, body: AddressIn, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Add an address for a client (e.g. while booking for them on the phone)."""
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found.")
    a = Address(client_id=c.id, **body.model_dump())
    a.postcode = " ".join(a.postcode.upper().split())
    if not any(x.is_default for x in c.addresses if not x.archived):
        a.is_default = True
    db.add(a)
    db.commit()
    return ser.address(a)


@router.post("/clients/{client_id}/bookings", status_code=201)
def book_for_client(client_id: int, body: BookingRequest, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Book a collection (or a member's drop-off) for a client, e.g. by phone or for a concierge. Nothing is charged
    now: the order is settled after the atelier's review, like any other."""
    from app.services import bookings as bookings_svc, notices, sms
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found.")
    address = db.get(Address, body.address_id) if body.address_id is not None else None
    if body.address_id is not None and (not address or address.client_id != c.id or address.archived):
        raise HTTPException(404, "Address not found.")
    if body.phone.strip():
        if not (number := sms.valid_phone(body.phone)):
            raise HTTPException(400, "That doesn't look like a mobile number: a UK mobile (07…), or + and the country code.")
        c.phone = number
    elif not sms.valid_phone(c.phone or ""):
        raise HTTPException(400, "Add the client's mobile number, so the driver can text them on the day.")
    order = bookings_svc.place(
        db, c, address=address,
        collection=(body.collection.template_id, body.collection.day) if body.collection else None,
        dropoff=(body.dropoff.atelier_id, body.dropoff.day, body.dropoff.bags) if body.dropoff else None,
        delivery_slot=(body.delivery.template_id, body.delivery.day) if body.delivery else None,
        return_preference=body.return_preference, enforce_minimum=False, enforce_routes=False,
        requested_services=body.requested_services, client_notes=body.notes)
    order_svc.log(db, order, OrderStatus.awaiting_collection.value, f"Booked by {staff.name} for the client", staff.id)
    db.commit()
    db.refresh(order)
    notices.booking_confirmed(db, order)
    return ser.order(order, staff_view=True, detail=True)


@router.post("/bookings/{booking_id}/move")
def staff_move_booking(booking_id: int, body: SlotChoice, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Move a home collection or return to another time, for the client (no cut-off for staff)."""
    from app.services import bookings as bookings_svc, notices
    b = db.get(Booking, booking_id)
    if not b:
        raise HTTPException(404, "Booking not found.")
    bookings_svc.move(db, b, (body.template_id, body.day), by=staff.name)
    db.commit()
    notices.booking_moved(b)
    return ser.booking(b, staff_view=True)


@router.get("/earliest-return")
def earliest_return_after(collection_end: datetime, postcode: str | None = None, staff: StaffUser = Depends(ops),
                          db: Session = Depends(get_db)):
    """When a return can be booked for a collection ending at this time (the next route day, with a postcode)."""
    from app.services import bookings as bookings_svc
    return bookings_svc.ready_after(db, collection_end, postcode)


@router.post("/clients/{client_id}/membership/end")
def end_membership(client_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """End a membership now: cancels the Stripe subscription if Stripe still knows it, and stops member benefits."""
    import stripe as _stripe_lib
    from app.models import MembershipStatus
    c = db.get(Client, client_id)
    if not c or not c.membership or c.membership.status == MembershipStatus.cancelled:
        raise HTTPException(404, "This client has no membership to end.")
    m, note = c.membership, "Membership ended."
    if m.stripe_subscription_id and get_settings().stripe_enabled:
        try:
            payments._stripe().v1.subscriptions.cancel(m.stripe_subscription_id)
            note = "Membership ended and the Stripe subscription cancelled."
        except _stripe_lib.InvalidRequestError:
            # e.g. a subscription from test mode, which live Stripe doesn't know about.
            note = "Membership ended. Stripe had no matching subscription, so nothing was cancelled there."
    m.status, m.paused, m.resumes_at = MembershipStatus.cancelled, False, None
    db.commit()
    return {"note": note, "client": ser.client(c, staff_view=True)}


# Vault

@router.get("/vault")
def list_vault(status: VaultStatus | None = None, q: str | None = None, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    query = select(VaultItem).join(Client)
    query = query.where(VaultItem.status == status) if status else query.where(VaultItem.status != VaultStatus.retrieved)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(VaultItem.tag_code.ilike(like), VaultItem.description.ilike(like), VaultItem.location.ilike(like),
                                Client.last_name.ilike(like), Client.email.ilike(like)))
    return [ser.vault_item(v, True) for v in db.scalars(query.order_by(VaultItem.location, VaultItem.tag_code).limit(500))]


@router.patch("/vault/{item_id}")
def patch_vault(item_id: int, body: VaultPatch, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    v = db.get(VaultItem, item_id)
    if not v:
        raise HTTPException(404, "Vault item not found.")
    for k, val in body.model_dump(exclude_none=True).items():
        setattr(v, k, val)
    db.commit()
    return ser.vault_item(v, True)


@router.post("/vault/{item_id}/retrieved")
def mark_retrieved(item_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    v = db.get(VaultItem, item_id)
    if not v:
        raise HTTPException(404, "Vault item not found.")
    v.status = VaultStatus.retrieved
    v.retrieved_at = local_now()
    db.commit()
    return ser.vault_item(v, True)


# Settings: slots, services, staff

@router.get("/slots/templates")
def list_templates(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    rows = db.scalars(select(SlotTemplate).order_by(SlotTemplate.mode, SlotTemplate.window_type, SlotTemplate.weekday, SlotTemplate.start))
    return [ser.template(t) for t in rows]


@router.post("/slots/templates", status_code=201)
def add_template(body: SlotTemplateIn, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    start, end = time.fromisoformat(body.start), time.fromisoformat(body.end)
    if end <= start:
        raise HTTPException(400, "The window must end after it starts.")
    t = SlotTemplate(**body.model_dump(exclude={"start", "end"}), start=start, end=end)
    db.add(t)
    db.commit()
    return ser.template(t)


@router.patch("/slots/templates/{template_id}")
def patch_template(template_id: int, body: SlotTemplatePatch, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    t = db.get(SlotTemplate, template_id)
    if not t:
        raise HTTPException(404, "Slot not found.")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(t, k, v)
    db.commit()
    return ser.template(t)


@router.get("/slots/blackouts")
def list_blackouts(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    rows = db.scalars(select(SlotBlackout).where(SlotBlackout.day >= local_now().date()).order_by(SlotBlackout.day))
    return [{"id": b.id, "day": b.day.isoformat(), "reason": b.reason} for b in rows]


@router.post("/slots/blackouts", status_code=201)
def add_blackout(body: BlackoutIn, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    if db.scalar(select(SlotBlackout).where(SlotBlackout.day == body.day)):
        raise HTTPException(409, "That day is already closed.")
    b = SlotBlackout(day=body.day, reason=body.reason)
    db.add(b)
    db.commit()
    affected = db.scalar(select(func.count()).select_from(Booking).where(
        Booking.starts_at >= datetime.combine(body.day, time.min),
        Booking.starts_at < datetime.combine(body.day + timedelta(days=1), time.min),
        Booking.status == BookingStatus.scheduled))
    return {"id": b.id, "day": b.day.isoformat(), "reason": b.reason, "existing_bookings": affected}


@router.delete("/slots/blackouts/{blackout_id}", status_code=204)
def remove_blackout(blackout_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    b = db.get(SlotBlackout, blackout_id)
    if b:
        db.delete(b)
        db.commit()


@router.get("/services")
def list_services(staff: StaffUser = anyone, db: Session = Depends(get_db)):
    # Price-list items first, in the repository's order; the retired starting list last.
    return [ser.service(s) for s in db.scalars(select(Service).order_by((Service.product_category == "").asc(), Service.sort, Service.name))]


@router.post("/services", status_code=201)
def add_service(body: ServiceIn, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    if db.scalar(select(Service).where(Service.code == body.code)):
        raise HTTPException(409, "A service with this code already exists.")
    from app.services.content import unique_slug
    s = Service(**body.model_dump())
    s.collections = [c for c in body.collections if c in ("women", "men", "children", "pets")]
    if s.show_online:
        s.slug = unique_slug(db, body.name.split(" – ")[0], model=Service)
    db.add(s)
    db.commit()
    return ser.service(s)


@router.patch("/services/{service_id}")
def patch_service(service_id: int, body: ServicePatch, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    s = db.get(Service, service_id)
    if not s:
        raise HTTPException(404, "Service not found.")
    data = body.model_dump(exclude_none=True)
    if "collections" in data:
        data["collections"] = [c for c in data["collections"] if c in ("women", "men", "children", "pets")]
    for k, v in data.items():
        setattr(s, k, v)
    if s.show_online and not s.slug:
        from app.services.content import unique_slug
        s.slug = unique_slug(db, s.name.split(" – ")[0], model=Service)
    db.commit()
    return ser.service(s)


@router.get("/team")
def list_team(staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    return [ser.staff(s) for s in db.scalars(select(StaffUser).order_by(StaffUser.name))]


@router.post("/team", status_code=201)
def add_team(body: StaffCreate, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    if find_staff_by_email(db, body.email):
        raise HTTPException(409, "Someone with this email is already on the team.")
    s = StaffUser(email=body.email.lower(), name=body.name, role=body.role, password_hash=hash_password(body.password))
    db.add(s)
    db.commit()
    return ser.staff(s)


@router.patch("/team/{staff_id}")
def patch_team(staff_id: int, body: StaffPatch, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    s = db.get(StaffUser, staff_id)
    if not s:
        raise HTTPException(404, "Team member not found.")
    if s.id == staff.id and (body.active is False or (body.role and body.role != StaffRole.admin)):
        raise HTTPException(409, "You can't remove your own admin access.")
    data = body.model_dump(exclude_none=True)
    if pw := data.pop("password", None):
        s.password_hash = hash_password(pw)
    for k, v in data.items():
        setattr(s, k, v)
    db.commit()
    return ser.staff(s)


# Apothecary shop

from app.models import Product, ProductVariant, ShopOrder, ShopOrderStatus, WaitlistEntry  # noqa: E402
from app.schemas import SellingSwitch, ShopOrderUpdate, VariantPatch  # noqa: E402
from app.services import letters, mailer, shop as shop_svc  # noqa: E402


def _shop_order(o: ShopOrder) -> dict:
    return {
        "id": o.id, "ref": o.ref, "status": o.status.value, "fulfilment": o.fulfilment, "email": o.email,
        "client": {"id": o.client.id, "name": o.client.full_name} if o.client else None,
        "subtotal_pence": o.subtotal_pence, "shipping_pence": o.shipping_pence, "total_pence": o.total_pence,
        "address": o.shipping_address or {}, "tracking": o.tracking, "created_at": ser.iso(o.created_at),
        "paid_at": ser.iso(o.paid_at), "dispatched_at": ser.iso(o.dispatched_at), "stock_issue": o.stock_issue,
        "lines": [{"name": l.name, "variant": l.variant_label, "qty": l.quantity, "unit_price_pence": l.unit_price_pence}
                  for l in o.lines],
    }


@router.get("/shop")
def shop_overview(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    waitlist = db.scalars(select(WaitlistEntry).order_by(WaitlistEntry.created_at.desc())).all()
    to_pack = db.scalar(select(func.count()).select_from(ShopOrder).where(ShopOrder.status == ShopOrderStatus.paid))
    return {"selling": shop_svc.selling(db), "to_pack": to_pack,
            "waitlist": [{"name": f"{w.first_name} {w.surname}".strip(), "email": w.email, "source": w.source,
                          "joined": ser.iso(w.created_at), "notified": ser.iso(w.notified_at)} for w in waitlist]}


@router.post("/shop/selling")
def shop_selling(body: SellingSwitch, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    sent = shop_svc.set_selling(db, body.on)
    return {"selling": shop_svc.selling(db), "emails_sent": sent}


@router.get("/shop/products")
def shop_products(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    rows = db.scalars(select(Product).order_by(Product.sort, Product.name))
    return [{"id": p.id, "name": p.name, "slug": p.slug, "menu": f"{p.menu_sub} / {p.menu_item}", "active": p.active,
             "summary": p.summary or "", "image": p.image or "",
             "variants": [{"id": v.id, "sku": v.sku, "label": v.label, "price_pence": v.price_pence, "stock": v.stock,
                           "active": v.active} for v in p.variants]} for p in rows]


@router.patch("/shop/variants/{variant_id}")
def shop_variant(variant_id: int, body: VariantPatch, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    v = db.get(ProductVariant, variant_id)
    if not v:
        raise HTTPException(404, "Option not found.")
    for k, val in body.model_dump(exclude_none=True).items():
        setattr(v, k, val)
    db.commit()
    return {"id": v.id, "price_pence": v.price_pence, "stock": v.stock, "active": v.active}


@router.get("/shop/orders")
def shop_orders(status: str = "open", staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    q = select(ShopOrder)
    if status == "open":
        q = q.where(ShopOrder.status == ShopOrderStatus.paid)
    elif status != "all":
        q = q.where(ShopOrder.status == ShopOrderStatus(status))
    return [_shop_order(o) for o in db.scalars(q.order_by(ShopOrder.created_at.desc()).limit(200))]


@router.post("/shop/orders/{order_id}/status")
def shop_order_status(order_id: int, body: ShopOrderUpdate, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    o = db.get(ShopOrder, order_id)
    if not o:
        raise HTTPException(404, "Order not found.")
    allowed = {"dispatched": {ShopOrderStatus.paid}, "collected": {ShopOrderStatus.paid}, "cancelled": {ShopOrderStatus.pending_payment}}
    if body.status not in allowed or o.status not in allowed[body.status]:
        raise HTTPException(409, f"An order that is {o.status.value.replace('_', ' ')} can't be marked {body.status}.")
    o.status = ShopOrderStatus(body.status)
    if body.status == "dispatched":
        o.dispatched_at = local_now()
        o.tracking = body.tracking.strip()[:120]
        if o.email:
            letters.send(o.email, f"Your LAVE order {o.ref} is on its way", shop_svc.order_first_name(o), [
                f"Good news: your Apothecary order {o.ref} has left the atelier and is on its way to you.",
                *([f"Tracking number: {o.tracking}"] if o.tracking else []),
                letters.Button("View your order", shop_svc.order_url(o)),
                "If anything isn't quite right when it arrives, simply reply to this email and we'll put it right.",
            ], f"{letters.CARE} Thank you for bringing our care into your home.")
    elif body.status == "collected":
        o.dispatched_at = local_now()
    db.commit()
    return _shop_order(o)


# Journal, pages, uploads and messages

import secrets as _secrets  # noqa: E402
from pathlib import Path as _Path  # noqa: E402

from fastapi import File, UploadFile  # noqa: E402

from app.models import ContactMessage, PageContent, Post, PostStatus  # noqa: E402
from app.schemas import AttendanceIn, MarkdownIn, PageIn, PostIn, PublishChange, WalkInIn  # noqa: E402
from app.services import content as cms  # noqa: E402

IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/avif": ".avif"}
MAX_UPLOAD = 8 * 1024 * 1024


def _post(p: Post, full: bool = False) -> dict:
    out = {"id": p.id, "slug": p.slug, "kind": p.kind, "title": p.title, "excerpt": p.excerpt, "status": p.status.value,
           "published_at": ser.iso(p.published_at), "updated_at": ser.iso(p.updated_at), "cover_image": p.cover_image,
           "cover_url": cms.image(p.cover_image), "event_starts_at": ser.iso(p.event_starts_at)}
    if full:
        out.update(body=p.body, author=p.author, event_location=p.event_location, event_theme=p.event_theme,
                   members_only=p.members_only, outlet=p.outlet, external_url=p.external_url,
                   event_ends_at=ser.iso(p.event_ends_at), event_note=p.event_note, event_link=p.event_link,
                   event_link_label=p.event_link_label, event_audiences=p.event_audiences or [],
                   **{k: getattr(p, k) for k in EVENT_PAGE_FIELDS})
    return out


EVENT_PAGE_FIELDS = ("event_price", "event_capacity", "event_places_each", "event_address", "event_address_private",
                     "event_included", "event_bring", "event_timings", "event_good_to_know", "event_quote",
                     "event_second_image", "event_host_name", "event_host_bio", "event_host_image")


def _parse_dt(value: str | None):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(400, "Use a date and time like 2026-11-20T18:30.") from exc


def _event_end(body: PostIn):
    starts, ends = _parse_dt(body.event_starts_at), _parse_dt(body.event_ends_at)
    if ends and starts and ends < starts:
        raise HTTPException(400, "The event can't end before it starts.")
    if unknown := set(body.event_audiences) - set(cms.AUDIENCES) - set(cms.OLD_AUDIENCES):
        raise HTTPException(400, f"Unknown group: {', '.join(sorted(unknown))}.")
    if body.event_link and not body.event_link.startswith(("https://", "http://", "/")):
        raise HTTPException(400, "The booking link should start with https:// (or / for a page on lavelondon.com).")
    return ends


@router.get("/posts")
def list_posts(kind: str | None = None, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    q = select(Post)
    if kind:
        q = q.where(Post.kind == kind)
    return [_post(p) for p in db.scalars(q.order_by(Post.updated_at.desc()))]


@router.post("/posts", status_code=201)
def create_post(body: PostIn, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    data = body.model_dump(exclude={"slug", "event_starts_at", "event_ends_at"})
    p = Post(**data, slug=cms.unique_slug(db, body.slug or body.title), event_starts_at=_parse_dt(body.event_starts_at),
             event_ends_at=_event_end(body), status=PostStatus.draft)
    p.event_audiences = cms.audiences(p.event_audiences)
    db.add(p)
    db.commit()
    return _post(p, full=True)


@router.get("/posts/{post_id}")
def get_post(post_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    p = db.get(Post, post_id)
    if not p:
        raise HTTPException(404, "Post not found.")
    return _post(p, full=True)


@router.patch("/posts/{post_id}")
def update_post(post_id: int, body: PostIn, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    p = db.get(Post, post_id)
    if not p:
        raise HTTPException(404, "Post not found.")
    for k, v in body.model_dump(exclude={"slug", "event_starts_at", "event_ends_at"}).items():
        setattr(p, k, v)
    p.event_starts_at = _parse_dt(body.event_starts_at)
    p.event_ends_at = _event_end(body)
    p.event_audiences = cms.audiences(p.event_audiences)
    if body.slug and body.slug != p.slug:
        p.slug = cms.unique_slug(db, body.slug, current_id=p.id)
    db.commit()
    return _post(p, full=True)


@router.get("/posts/{post_id}/reservations")
def event_reservations(post_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """The guest list for a LAVE Experience: confirmed first, then the waiting list in order, then cancelled."""
    from app.models import EventReservation
    from app.services import experiences as exp
    p = db.get(Post, post_id)
    if not p or p.kind != "event":
        raise HTTPException(404, "Event not found.")
    order = {exp.CONFIRMED: 0, exp.WAITLIST: 1, exp.CANCELLED: 2}
    rows = sorted(db.scalars(select(EventReservation).where(EventReservation.post_id == p.id)).all(),
                  key=lambda r: (order.get(r.status, 3), r.created_at))
    return {"capacity": p.event_capacity, "taken": exp.taken(db, p), "left": exp.places_left(db, p),
            "page": exp.url(p), "started": exp.has_started(p),
            "attended": sum(r.places for r in rows if r.attended), "reservations": [
                {"id": r.id, "client_id": r.client_id, "name": r.client.full_name, "email": r.client.email,
                 "phone": r.client.phone, "places": r.places, "status": r.status, "note": r.note,
                 "attended": r.attended, "walk_in": bool(r.walk_in), "reserved_at": ser.iso(r.created_at), "cancelled_at": ser.iso(r.cancelled_at)}
                for r in rows]}


@router.post("/reservations/{reservation_id}/attendance")
def mark_attendance(reservation_id: int, body: AttendanceIn, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Tick a guest off as came or didn't come (or clear it). Shown on the guest list and the client's profile."""
    from app.models import EventReservation
    from app.services import experiences as exp
    r = db.get(EventReservation, reservation_id)
    if not r:
        raise HTTPException(404, "Reservation not found.")
    exp.mark_attendance(r, body.attended)
    db.commit()
    return {"id": r.id, "attended": r.attended}


@router.post("/posts/{post_id}/walk-ins", status_code=201)
def add_walk_in(post_id: int, body: WalkInIn, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Add a guest who came without reserving: pick an existing client, or give an email to find or create one."""
    from app.services import experiences as exp
    p = db.get(Post, post_id)
    if not p or p.kind != "event":
        raise HTTPException(404, "Event not found.")
    if body.client_id:
        c = db.get(Client, body.client_id)
        if not c:
            raise HTTPException(404, "Client not found.")
    elif body.email:
        email = body.email.lower()
        c = db.scalar(select(Client).where(Client.email == email))
        if c is None:
            c = Client(email=email, first_name=body.first_name.strip(), last_name=body.last_name.strip(),
                       phone=body.phone.strip())
            db.add(c)
            db.flush()
    else:
        raise HTTPException(400, "Choose a client or enter the guest's email.")
    r = exp.add_walk_in(db, p, c, body.places)
    db.commit()
    return {"id": r.id, "client_id": c.id, "name": c.full_name}


@router.post("/reservations/{reservation_id}/cancel")
def cancel_reservation(reservation_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Cancel a guest's place (they're told by email); the waiting list moves up."""
    from app.models import EventReservation
    from app.services import experiences as exp
    r = db.get(EventReservation, reservation_id)
    if not r or r.status == exp.CANCELLED:
        raise HTTPException(404, "Reservation not found.")
    moved = exp.cancel(db, r)
    db.commit()
    exp.notify(r, "cancelled_by_lave")
    for m in moved:
        exp.notify(m, "promoted")
    return {"cancelled": r.id, "moved_up": [m.client.full_name for m in moved]}


@router.post("/posts/{post_id}/publish")
def publish_post(post_id: int, body: PublishChange, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    p = db.get(Post, post_id)
    if not p:
        raise HTTPException(404, "Post not found.")
    if body.publish:
        if not p.title.strip() or (p.kind != "press" and not p.body.strip()):
            raise HTTPException(409, "Add a title and some text before publishing.")
        if p.kind == "event" and not p.event_starts_at:
            raise HTTPException(409, "Add the event's date and time before publishing.")
        p.status = PostStatus.published
        p.published_at = _parse_dt(body.published_at) or p.published_at or local_now()
    else:
        p.status = PostStatus.draft
    db.commit()
    return _post(p, full=True)


@router.delete("/posts/{post_id}", status_code=204)
def delete_post(post_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = db.get(Post, post_id)
    if p:
        db.delete(p)
        db.commit()


@router.post("/markdown")
def preview_markdown(body: MarkdownIn, staff: StaffUser = Depends(ops)):
    return {"html": cms.render_markdown(body.text)}


@router.get("/pages")
def list_pages(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    return [{"id": pg.id, "path": pg.path, "title": pg.title, "intro": pg.intro, "body": pg.body, "image": pg.image,
             "published": pg.published, "updated_at": ser.iso(pg.updated_at)}
            for pg in db.scalars(select(PageContent).order_by(PageContent.path))]


@router.patch("/pages/{page_id}")
def update_page(page_id: int, body: PageIn, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    pg = db.get(PageContent, page_id)
    if not pg:
        raise HTTPException(404, "Page not found.")
    for k, v in body.model_dump().items():
        setattr(pg, k, v)
    db.commit()
    return {"id": pg.id, "published": pg.published}


@router.post("/uploads", status_code=201)
async def upload_image(file: UploadFile = File(...), staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    ext = IMAGE_TYPES.get(file.content_type or "")
    if not ext:
        raise HTTPException(400, "Upload a JPEG, PNG, WebP or AVIF image.")
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Images must be 8 MB or smaller.")
    # Check the file really is the image type it claims to be.
    looks_right = {
        ".jpg": data.startswith(b"\xff\xd8\xff"),
        ".png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        ".webp": data[:4] == b"RIFF" and data[8:12] == b"WEBP",
        ".avif": data[4:12] in (b"ftypavif", b"ftypavis"),
    }[ext]
    if not looks_right:
        raise HTTPException(400, "That file doesn't look like an image.")
    m = media_svc.save_bytes(db, data, ext, file.filename or "")
    db.commit()
    return {"id": m.id, "url": m.url}


@router.get("/messages")
def list_messages(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    return [{"id": m.id, "name": m.name, "email": m.email, "topic": m.topic, "message": m.message, "handled": m.handled,
             "created_at": ser.iso(m.created_at)}
            for m in db.scalars(select(ContactMessage).order_by(ContactMessage.created_at.desc()).limit(200))]


@router.post("/messages/{message_id}/handled")
def message_handled(message_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    m = db.get(ContactMessage, message_id)
    if not m:
        raise HTTPException(404, "Message not found.")
    m.handled = not m.handled
    db.commit()
    return {"id": m.id, "handled": m.handled}


@router.get("/newsletter")
def newsletter_list(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.models import NewsletterSignup
    from app.services import newsletter
    rows = db.scalars(select(NewsletterSignup).order_by(NewsletterSignup.created_at.desc())).all()
    return {"klaviyo": newsletter.configured(),
            "signups": [{"email": n.email, "page": n.page, "created_at": ser.iso(n.created_at),
                         "sent_at": ser.iso(n.sent_to_klaviyo_at), "error": n.klaviyo_error} for n in rows]}


@router.post("/newsletter/send")
def newsletter_send(staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """Send sign-ups Klaviyo doesn't have yet: those from before it was set up, or when it didn't answer."""
    from app.services import newsletter
    if not newsletter.configured():
        raise HTTPException(400, "Klaviyo isn't set up: add LAVE_KLAVIYO_PUBLIC_KEY and LAVE_KLAVIYO_LIST_ID in Render → lave-os → Environment.")
    sent, waiting = newsletter.push_waiting(db)
    return {"sent": sent, "waiting": waiting}



# Website editing: content documents, image library, products

from fastapi import BackgroundTasks  # noqa: E402

from app.models import Media, SiteContent  # noqa: E402
from app.schemas import ContentSave, MediaPatch, ProductIn, ProductPatch, TestEmailIn, VariantIn  # noqa: E402
from app.services import media as media_svc  # noqa: E402
from app.site import store  # noqa: E402
from app.site.defaults import DOCUMENTS  # noqa: E402


@router.get("/content")
def list_content(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    rows = {r.key: r for r in db.scalars(select(SiteContent))}
    return [{"key": k, "title": spec["title"], "help": spec["help"], "customised": k in rows,
             "updated_at": ser.iso(rows[k].updated_at) if k in rows else None,
             "updated_by": rows[k].updated_by if k in rows else ""} for k, spec in DOCUMENTS.items()]


@router.get("/content/{key}")
def get_content(key: str, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    spec = DOCUMENTS.get(key)
    if not spec:
        raise HTTPException(404, "Unknown content.")
    return {"key": key, "title": spec["title"], "help": spec["help"], "value": store.load(db).docs[key],
            "locked": spec.get("locked", []), "readonly": spec.get("readonly", []),
            "customised": db.get(SiteContent, key) is not None}


@router.put("/content/{key}")
def save_content(key: str, body: ContentSave, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"value": store.save(db, key, body.value, staff.name)}


@router.post("/content/{key}/reset")
def reset_content(key: str, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    if key not in DOCUMENTS:
        raise HTTPException(404, "Unknown content.")
    store.reset(db, key)
    return {"value": store.load(db).docs[key]}


@router.get("/media")
def list_media(q: str = "", staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    query = select(Media).order_by(Media.created_at.desc(), Media.id.desc())
    rows = [m for m in db.scalars(query.limit(1000)) if not q or q.lower() in (m.filename + " " + m.alt).lower()]
    borrowed = len(media_svc.borrowed_urls(db, store.load(db).docs))
    return {"items": [{"id": m.id, "url": m.url, "filename": m.filename, "alt": m.alt, "size_bytes": m.size_bytes,
                       "from_wordpress": bool(m.source_url), "created_at": ser.iso(m.created_at)} for m in rows],
            "still_on_wordpress": borrowed, "import": media_svc.STATUS}


@router.patch("/media/{media_id}")
def patch_media(media_id: int, body: MediaPatch, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    m = db.get(Media, media_id)
    if not m:
        raise HTTPException(404, "Image not found.")
    m.alt = body.alt.strip()
    db.commit()
    return {"id": m.id, "alt": m.alt}


def _run_import():
    from app.db import SessionLocal
    with SessionLocal() as db:
        media_svc.import_wordpress(db, store.load(db).docs)


@router.post("/media/import-wordpress", status_code=202)
def import_wordpress(background: BackgroundTasks, staff: StaffUser = Depends(admin_only)):
    if media_svc.STATUS["running"]:
        raise HTTPException(409, "The import is already running.")
    media_svc.STATUS.update(running=True, total=0, done=0, copied=0, failed=[], finished_at=None)
    background.add_task(_run_import)
    return media_svc.STATUS


@router.post("/shop/products", status_code=201)
def create_product(body: ProductIn, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services.content import unique_slug
    p = Product(**body.model_dump(), slug=unique_slug(db, body.name, model=Product),
                sort=(db.scalar(select(func.max(Product.sort))) or 0) + 1)
    db.add(p)
    db.commit()
    return {"id": p.id, "slug": p.slug}


@router.patch("/shop/products/{product_id}")
def patch_product(product_id: int, body: ProductPatch, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = db.get(Product, product_id)
    if not p:
        raise HTTPException(404, "Product not found.")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(p, k, v)
    db.commit()
    return {"id": p.id}


@router.post("/shop/products/{product_id}/variants", status_code=201)
def add_variant(product_id: int, body: VariantIn, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = db.get(Product, product_id)
    if not p:
        raise HTTPException(404, "Product not found.")
    if any(v.size == body.size and (v.scent or "") == body.scent for v in p.variants):
        raise HTTPException(409, "That size and scent already exists for this product.")
    sku = "-".join(x for x in [p.slug, body.size, body.scent] if x).upper().replace(" ", "")[:55]
    while db.scalar(select(ProductVariant).where(ProductVariant.sku == sku)):
        sku = sku[:52] + "-" + _secrets.token_hex(1).upper()
    v = ProductVariant(product_id=p.id, sku=sku, **body.model_dump())
    db.add(v)
    db.commit()
    return {"id": v.id, "sku": v.sku}


# Email: settings check and test message

@router.get("/email")
def email_status(staff: StaffUser = Depends(admin_only)):
    s = get_settings()
    return {"configured": bool(s.smtp_host), "host": s.smtp_host, "port": s.smtp_port, "user": s.smtp_user,
            "mail_from": s.mail_from, "send_to": staff.email}


@router.post("/email/test")
def email_test(body: TestEmailIn | None = None, staff: StaffUser = Depends(admin_only)):
    # Any address can be chosen, so the founder can check mail reaches outside inboxes (Gmail, iCloud), not just lavelondon.com.
    to = (body and body.to) or staff.email
    try:
        mailer.send(to, "LAVE OS test email",
                    "Hello,\n\nThis is a test from LAVE OS. If you can read it, sign-in links, password resets "
                    "and receipts will reach your clients.\n\nLAVE", raise_errors=True)
    except mailer.MailError as e:
        raise HTTPException(502, str(e))
    return {"sent_to": to}


# Product repository (admins only: it carries costs and margins)

from fastapi import File, Form, UploadFile  # noqa: E402
from fastapi.responses import Response as _Response  # noqa: E402

from app.models import Pack  # noqa: E402
from app.schemas import PackIn, RepoItemIn, RepoItemPatch, RepoRules  # noqa: E402
from app.services import repository as repo  # noqa: E402


def _repo_item(s: Service) -> dict:
    return {**ser.service(s), "cost_pence": s.cost_pence, "price_basis": s.price_basis, "internal_notes": s.internal_notes,
            "margin": repo.margin(s.price_pence, s.cost_pence), "sort": s.sort,
            "pack_pence": s.price_pence * 5 if s.sale_mode in ("pack", "single_or_pack") else None}


def _repo_pack(p: Pack, by_id: dict) -> dict:
    fig = repo.pack_figures(p, by_id)
    return {"id": p.id, "slug": p.slug, "name": p.name, "kind": p.kind, "note": p.note, "summary": p.summary, "months": p.months or [],
            "image": p.image, "active": p.active, "show_online": p.show_online, "price_pence": fig["price_pence"], "count": fig["count"],
            "cost_pence": fig["cost_pence"], "margin": fig["margin"], "unavailable": fig["unavailable"],
            "items": [{"service_id": s.id, "qty": q, "name": s.name, "price_pence": s.price_pence} for s, q in fig["lines"]]}


@router.get("/repository")
def repository_overview(staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    all_items = repo.items(db)
    by_id = {s.id: s for s in all_items}
    rules = repo.rules(db)
    active = [s for s in all_items if s.active]
    margins = [repo.margin(s.price_pence, s.cost_pence) for s in active]
    categories = list(dict.fromkeys(s.product_category for s in all_items))
    return {
        "items": [_repo_item(s) for s in all_items],
        "categories": categories,
        "sale_modes": repo.SALE_LABELS,
        "service_types": sorted({s.service_type for s in all_items if s.service_type}),
        "collections": repo.COLLECTION_PAGES,
        "category_images": repo.category_images(db),
        "packs": [_repo_pack(p, by_id) for p in repo.packs(db)],
        "rules": _rules_with_fees(db),
        "stats": {"items": len(active), "online": sum(1 for s in active if s.show_online),
                  "missing_cost": sum(1 for m in margins if m is None), "quote": sum(1 for s in active if s.sale_mode == "quote"),
                  "low_margin": sum(1 for m in margins if m is not None and m < rules["minimum_margin"]),
                  "packs": sum(1 for p in repo.packs(db) if p.active)},
    }


def _apply_item(s: Service, data: dict, db: Session) -> None:
    from app.models import ServiceCategory
    for k, v in data.items():
        if k == "collections":
            v = [c for c in (v or []) if c in repo.COLLECTION_PAGES]
        setattr(s, k, v)
    s.category = repo._SERVICE_CATEGORY.get(s.service_type, ServiceCategory.clean)
    s.unit = {"per_m2": "m2", "per_kg": "kg"}.get(s.sale_mode, "item")


@router.post("/repository/items", status_code=201)
def repository_add_item(body: RepoItemIn, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    if db.scalar(select(Service.id).where(Service.product_category != "", func.lower(Service.name) == body.name.strip().lower())):
        raise HTTPException(409, "There's already an item with that name.")
    data = body.model_dump()
    collections = data.pop("collections")
    s = Service(code=repo._new_code(db, body.name), active=True, tags=[],
                sort=(db.scalar(select(func.max(Service.sort))) or 0) + 1)
    _apply_item(s, data, db)
    s.slug = repo._unique_slug(db, s.name)
    s.collections = collections if collections is not None else repo.default_collections(s.product_category, s.name)
    db.add(s)
    db.commit()
    return _repo_item(s)


@router.patch("/repository/items/{item_id}")
def repository_edit_item(item_id: int, body: RepoItemPatch, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    s = db.get(Service, item_id)
    if not s or not s.product_category:
        raise HTTPException(404, "Item not found.")
    data = body.model_dump(exclude_unset=True)
    if "name" in data and data["name"] != s.name:
        if db.scalar(select(Service.id).where(Service.product_category != "", func.lower(Service.name) == data["name"].strip().lower(),
                                              Service.id != s.id)):
            raise HTTPException(409, "There's already an item with that name.")
    _apply_item(s, data, db)
    db.commit()
    return _repo_item(s)


def _pack_fields(p: Pack, body: PackIn, db: Session) -> None:
    ids = [line.service_id for line in body.items]
    found = set(db.scalars(select(Service.id).where(Service.id.in_(ids), Service.product_category != "")))
    if missing := [i for i in ids if i not in found]:
        raise HTTPException(400, f"Unknown items in the pack: {missing}.")
    p.name, p.kind, p.note, p.summary, p.image = body.name.strip(), body.kind, body.note, body.summary, body.image
    p.items = [line.model_dump() for line in body.items]
    p.months = sorted({m for m in body.months if 1 <= m <= 12})
    p.active, p.show_online = body.active, body.show_online


@router.post("/repository/packs", status_code=201)
def repository_add_pack(body: PackIn, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services.content import unique_slug
    p = Pack(slug=unique_slug(db, body.name, model=Pack), sort=(db.scalar(select(func.max(Pack.sort))) or 0) + 1)
    _pack_fields(p, body, db)
    db.add(p)
    db.commit()
    return _repo_pack(p, {s.id: s for s in repo.items(db)})


@router.put("/repository/packs/{pack_id}")
def repository_edit_pack(pack_id: int, body: PackIn, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = db.get(Pack, pack_id)
    if not p:
        raise HTTPException(404, "Pack not found.")
    _pack_fields(p, body, db)
    db.commit()
    return _repo_pack(p, {s.id: s for s in repo.items(db)})


@router.delete("/repository/packs/{pack_id}", status_code=204)
def repository_delete_pack(pack_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = db.get(Pack, pack_id)
    if not p:
        raise HTTPException(404, "Pack not found.")
    db.delete(p)
    db.commit()


@router.put("/repository/category-image")
def repository_category_image(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    category, image = str(body.get("category", "")).strip(), str(body.get("image", "")).strip()[:400]
    if not category or category not in {s.product_category for s in repo.items(db)}:
        raise HTTPException(404, "Unknown category.")
    if image and not image.startswith(("/", "https://")):
        raise HTTPException(400, "Choose an image from the library.")
    images = repo.set_category_image(db, category, image)
    db.commit()
    return images


@router.put("/repository/rules")
def repository_rules(body: RepoRules, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    fees = {"nonmember_saver_under_pence": body.nonmember_saver_pence, "nonmember_one_hour_pence": body.nonmember_one_hour_pence}
    for k, v in body.model_dump(exclude={"nonmember_saver_pence", "nonmember_one_hour_pence"}).items():
        repo.set_setting(db, "rules_text" if k == "text" else k, v)
    db.commit()
    if any(v is not None for v in fees.values()):
        delivery_svc.save_config(db, {k: v for k, v in fees.items() if v is not None})
    return _rules_with_fees(db)


def _rules_with_fees(db: Session) -> dict:
    """The pricing rules, with the non-member collection & return charges shown beside them."""
    cfg = delivery_svc.config(db)
    return {**repo.rules(db), "nonmember_saver_pence": cfg["nonmember_saver_under_pence"],
            "nonmember_one_hour_pence": cfg["nonmember_one_hour_pence"]}


@router.post("/repository/import")
async def repository_import(file: UploadFile = File(...), apply: bool = Form(False), retire_missing: bool = Form(False),
                            staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    raw = await file.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(400, "That file is over 5 MB. Export just the item list as CSV.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    if not apply:
        return repo.preview_import(db, text)
    result = repo.apply_import(db, text, retire_missing=retire_missing)
    if not result["applied"]:
        raise HTTPException(400, " ".join(result["problems"][:5]))
    return result


@router.get("/repository/export.csv")
def repository_export(staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services.clock import local_now
    return _Response(repo.export_csv(db), media_type="text/csv",
                     headers={"Content-Disposition": f'attachment; filename="LAVE_Products_{local_now():%Y-%m-%d}.csv"'})


# Collection & delivery: settings, service area, atelier locations and drop-off check-in

from app.schemas import AreaAdd, AtelierIn, DropOffCheckIn, ReturnRequest, UnbookedDropOff  # noqa: E402
from app.services import area as area_svc, ateliers as atelier_svc, delivery as delivery_svc  # noqa: E402
from app.services import bookings as bookings_svc  # noqa: E402


@router.get("/delivery-settings")
def get_delivery_settings(staff: StaffUser = anyone, db: Session = Depends(get_db)):
    hols = sorted(d for d in delivery_svc.bank_holidays(db) if d >= local_now().date())
    from app.services import billing, sms
    return {**delivery_svc.config(db), "bank_holidays": [d.isoformat() for d in hols[:12]], "texts": sms.configured(),
            "credit_expiry_days": billing.credit_expiry_days(db)}


@router.put("/delivery-settings")
def put_delivery_settings(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    try:
        delivery_svc.save_config(db, body)
    except (TypeError, ValueError):
        raise HTTPException(400, "Check the amounts: whole pence, and hours as a whole number.")
    return get_delivery_settings(staff, db)


# Zones and route days (services/routes.py)

@router.get("/routes")
def get_routes(staff: StaffUser = anyone, db: Session = Depends(get_db)):
    from app.services import routes
    cfg = routes.config(db)
    today = local_now().date()
    board = routes.day_board(db, today, today + timedelta(days=21), cfg)
    route_days = set(routes.days_for(cfg, None))
    return {**cfg, "coverage": routes.coverage(db),
            "zone_text": {z["code"]: routes.describe(cfg, z)["text"] for z in cfg["zones"]},
            "board": [{"day": d.isoformat(), **info} for d, info in board.items() if d.weekday() in route_days]}


@router.put("/routes")
def put_routes(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import routes
    try:
        routes.save_config(db, body)
    except (TypeError, ValueError):
        raise HTTPException(400, "Check the days and times.")
    return get_routes(staff, db)


# The run for a route day, planned the evening before (services/route_plan.py)

def _run_day(day: str | None) -> date:
    try:
        return date.fromisoformat(day) if day else local_now().date() + timedelta(days=1)
    except ValueError:
        raise HTTPException(400, "Give the day like 2026-12-17.")


@router.get("/route-plan")
def get_route_plan(day: str | None = None, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    from app.services import route_plan, routes
    d = _run_day(day)
    route_plan.plan(db, d)
    db.commit()
    cfg = routes.config(db)
    return {"day": d.isoformat(), "stops": route_plan.describe(db, d), "send_eta_at": cfg["send_eta_at"],
            "minutes_per_stop": cfg["minutes_per_stop"]}


@router.post("/route-plan/{booking_id}/move")
def move_route_stop(booking_id: int, body: dict, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    from app.services import route_plan
    b = db.get(Booking, booking_id)
    if not b:
        raise HTTPException(404, "Booking not found.")
    route_plan.move(db, b, -1 if int(body.get("by", 1)) < 0 else 1)
    db.commit()
    return get_route_plan(b.starts_at.date().isoformat(), staff, db)


@router.post("/route-plan/send")
def send_route_times(day: str | None = None, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    from app.services import route_plan
    d = _run_day(day)
    sent = route_plan.send_arrival_times(db, d)
    return {**get_route_plan(d.isoformat(), staff, db), "sent": sent}


# Partner buildings (concierge): each visit's pack list (services/routes.py buildings)

@router.get("/buildings/{slug}/visits")
def building_visits(slug: str, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    """The next visits, each with what to take back to the concierge and what to collect."""
    from app.services import routes
    cfg = routes.config(db)
    b = next((x for x in cfg["buildings"] if x["slug"] == slug), None)
    if not b:
        raise HTTPException(404, "Building not found.")
    today = local_now().date()
    rows = db.scalars(select(Booking).join(Address, Booking.address_id == Address.id).where(
        Booking.starts_at >= datetime.combine(today, time.min), Booking.starts_at < datetime.combine(today + timedelta(days=14), time.min),
        Booking.status.not_in([BookingStatus.cancelled]), Booking.mode == BookingMode.lave_collects)
        .order_by(Booking.starts_at)).all()
    rows = [r for r in rows if r.address and routes._norm_postcode(r.address.postcode) in b["postcodes"]]
    visits: dict[str, list] = {}
    for r in rows:
        visits.setdefault(r.starts_at.date().isoformat(), []).append({
            "id": r.id, "kind": r.kind.value, "status": r.status.value, "client": r.client.first_name + " " + (r.client.last_name or ""),
            "flat": r.address.line1, "concierge": r.leave_at_concierge, "order_id": r.order_id,
            "order_ref": r.order.ref if r.order else "", "bag_codes": r.bag_codes,
            "phone": r.client.phone or ""})
    nxt = []
    d = today
    while len(nxt) < 4 and d < today + timedelta(days=28):
        if d.weekday() in b["days"]:
            nxt.append(d.isoformat())
        d += timedelta(days=1)
    return {"building": b, "link": f"/buildings/{b['slug']}/",
            "visits": [{"day": day, "stops": visits.get(day, [])} for day in sorted(set(nxt) | set(visits))]}


# Resell pieces (Atelier → Rehome → Resell)

@router.get("/resell")
def resell_list(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.services import resell
    return {"pieces": [resell.describe(p) for p in resell.pieces(db, online_only=False)],
            "categories": resell.CATEGORIES, "conditions": resell.CONDITIONS, "statuses": resell.STATUSES}


@router.post("/resell", status_code=201)
def resell_create(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import resell
    return resell.describe(resell.create(db, body))


@router.patch("/resell/{piece_id}")
def resell_update(piece_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.models import ResalePiece
    from app.services import resell
    piece = db.get(ResalePiece, piece_id)
    if not piece:
        raise HTTPException(404, "Piece not found.")
    return resell.describe(resell.update(db, piece, body))


@router.delete("/resell/{piece_id}", status_code=204)
def resell_delete(piece_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.models import ResalePiece
    piece = db.get(ResalePiece, piece_id)
    if not piece:
        raise HTTPException(404, "Piece not found.")
    db.delete(piece)
    db.commit()


@router.get("/system")
def system_status(staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """Analytics, alerts, photo backups and the other outside services, as they are now."""
    from app.services import alerts, backups, bot_guard, sms
    s = get_settings()
    return {"analytics": bool(s.cf_analytics_token), "alert_email": s.alert_email or s.contact_address,
            "email": bool(s.smtp_host), "texts": sms.configured(), "turnstile": bot_guard.turnstile_on(),
            "photos_in_bucket": bool(s.storage_bucket), "backup": backups.status(db), "problems": list(alerts.RECENT),
            "health_url": f"{s.site_url}/healthz"}


@router.post("/system/backup", status_code=202)
def system_backup_now(staff: StaffUser = Depends(admin_only)):
    from app.services import backups
    if not backups.configured():
        raise HTTPException(409, "Set LAVE_STORAGE_BACKUP_BUCKET in Render first (see LAUNCH.md, \"Photo backups\").")
    import threading
    from app.db import SessionLocal

    def go():
        with SessionLocal() as db:
            backups.run(db, force=True)
    threading.Thread(target=go, daemon=True).start()
    return {"started": True}


@router.post("/system/test-alert")
def system_test_alert(staff: StaffUser = Depends(admin_only)):
    from app.services import alerts
    alerts._last_sent.pop("Test alert", None)
    sent = alerts.report("Test alert", f"{staff.name} sent a test alert from Settings → System. Nothing is wrong.")
    return {"sent": sent, "to": get_settings().alert_email or get_settings().contact_address}


@router.get("/journey")
def journey_overview(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Feedback after delivery, founding places, referrals and the journey settings."""
    from sqlalchemy import func as f
    from app.models import Client
    from app.services import journey
    return {"feedback": journey.feedback_list(db), "founding": journey.founding_places(db),
            "referrals": {"joined": db.scalar(select(f.count()).select_from(Client).where(Client.referred_by_id.is_not(None))) or 0,
                          "rewarded": db.scalar(select(f.count()).select_from(Client).where(Client.referral_rewarded_at.is_not(None))) or 0},
            "settings": journey.settings(db)}


@router.put("/journey/settings")
def journey_settings(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import journey
    try:
        return journey.save_settings(db, body)
    except (TypeError, ValueError):
        raise HTTPException(400, "Use whole numbers.")


def _email_key(key: str) -> str:
    from app.services import email_copy
    if key not in email_copy.EMAILS:
        raise HTTPException(404, "No such email.")
    return key


def _edits(body: dict | None) -> dict:
    fields = (body or {}).get("fields") or {}
    return {str(k): str(v) for k, v in fields.items()} if isinstance(fields, dict) else {}


@router.get("/journey/emails")
def journey_emails(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """The journey emails, with their wording (default or edited), for Admin → Journey → Emails."""
    from app.services import email_copy
    return {"emails": email_copy.catalogue(db), "send_to": staff.email}


@router.get("/journey/emails/{key}")
def journey_email(key: str, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.services import email_copy
    return email_copy.describe(db, _email_key(key)) | {"send_to": staff.email}


@router.post("/journey/emails/{key}/preview")
def journey_email_preview(key: str, body: dict | None = None, staff: StaffUser = Depends(ops),
                          db: Session = Depends(get_db)):
    """The email as a client would see it, with sample details, using the unsaved wording in the form."""
    from app.services import email_copy
    key = _email_key(key)
    try:
        edits = email_copy.check(key, _edits(body))
    except email_copy.CopyError as e:
        raise HTTPException(400, str(e))
    subject, _, html = email_copy.sample(db, key, edits)
    return {"subject": subject, "html": html}


@router.put("/journey/emails/{key}")
def journey_email_save(key: str, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import email_copy
    try:
        return email_copy.save(db, _email_key(key), _edits(body))
    except email_copy.CopyError as e:
        raise HTTPException(400, str(e))


@router.delete("/journey/emails/{key}")
def journey_email_reset(key: str, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import email_copy
    return email_copy.reset(db, _email_key(key))


@router.post("/journey/emails/{key}/test")
def journey_email_test(key: str, body: dict | None = None, staff: StaffUser = Depends(ops),
                       db: Session = Depends(get_db)):
    """Send the previewed email (sample details, unsaved wording) to the signed-in staff member only."""
    from app.services import email_copy
    key = _email_key(key)
    try:
        edits = email_copy.check(key, _edits(body))
    except email_copy.CopyError as e:
        raise HTTPException(400, str(e))
    subject, text, html = email_copy.sample(db, key, edits)
    try:
        mailer.send(staff.email, f"[Test] {subject}", text, html=html, raise_errors=True)
    except mailer.MailError as e:
        raise HTTPException(502, str(e))
    return {"sent_to": staff.email}


# Outsourcing partners (SoFresh, Orange, …): profiles, onboarding, rate cards. Terms and rates are admin-only.

from app.models import Partner  # noqa: E402
from app.services import partners as partner_svc  # noqa: E402


def _partner(db: Session, partner_id: int) -> Partner:
    p = db.get(Partner, partner_id)
    if not p:
        raise HTTPException(404, "Partner not found.")
    return p


def _partner_call(fn):
    try:
        return fn()
    except partner_svc.PartnerError as e:
        raise HTTPException(400, str(e))


@router.get("/partners")
def partners_list(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    admin = staff.role == StaffRole.admin
    rows = db.scalars(select(Partner).order_by(Partner.status, Partner.name)).all()
    from app.models import PartnerBatch, PartnerItem
    from app.services import partner_batches
    out_now = dict(db.execute(select(PartnerBatch.partner_id, func.count()).join(PartnerItem)
                              .where(PartnerItem.status == "at_partner").group_by(PartnerBatch.partner_id)).all())
    overdue = {}
    for r in partner_batches.due(db)["overdue"]:
        overdue[r["ref"]] = r
    late = {}
    for b in db.scalars(select(PartnerBatch).where(PartnerBatch.ref.in_(list(overdue)))):
        late[b.partner_id] = late.get(b.partner_id, 0) + overdue[b.ref]["outstanding"]
    return {"partners": [partner_svc.describe(p, admin) | {"at_partner": out_now.get(p.id, 0), "overdue": late.get(p.id, 0)}
                         for p in rows], "expiring": partner_svc.expiring(db), "admin": admin}


@router.post("/partners", status_code=201)
def partners_create(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = _partner_call(lambda: partner_svc.create(db, body, staff.email))
    return partner_svc.describe(p, True, full=True)


@router.get("/partners/{partner_id}")
def partner_get(partner_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    admin = staff.role == StaffRole.admin
    p = _partner(db, partner_id)
    out = partner_svc.describe(p, admin, full=True)
    from app.models import PartnerBatch, PartnerIncident
    from app.services import partner_batches
    out["batches"] = [partner_batches.describe(b, admin) for b in db.scalars(
        select(PartnerBatch).where(PartnerBatch.partner_id == p.id, PartnerBatch.status != "cancelled")
        .order_by(PartnerBatch.id.desc()).limit(50))]
    out["incidents"] = [partner_batches.describe_incident(i, admin) for i in db.scalars(
        select(PartnerIncident).where(PartnerIncident.partner_id == p.id).order_by(PartnerIncident.id.desc()).limit(50))]
    from app.models import PartnerStatement
    from app.services import partner_statements
    cost_keys = {"cost_pence", "avg_cost_pence", "cost_share_pct", "spend_per_week_pence", "spend_per_month_pence"}
    out["scorecard"] = [{k: v for k, v in partner_statements.scorecard(db, p, days).items() if admin or k not in cost_keys}
                        for days in (30, 90)]
    if admin:
        out["statements"] = [partner_statements.describe(st) for st in db.scalars(
            select(PartnerStatement).where(PartnerStatement.partner_id == p.id)
            .order_by(PartnerStatement.period_start.desc()).limit(24))]
    if admin:
        out["services"] = [{"id": s.id, "name": s.title, "category": s.product_category, "price_pence": s.price_pence}
                           for s in db.scalars(select(Service).where(Service.active.is_(True), Service.product_category != "")
                                               .order_by(Service.product_category, Service.sort, Service.id))]
    return out | {"admin": admin}


@router.put("/partners/{partner_id}")
def partner_update(partner_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Ops staff can update the operational profile; only admins change the role and commercial terms."""
    admin = staff.role == StaffRole.admin
    p = _partner(db, partner_id)
    _partner_call(lambda: partner_svc.update(db, p, body, staff.email, admin=admin))
    return partner_svc.describe(p, admin, full=True)


@router.put("/partners/{partner_id}/checklist/{step}")
def partner_tick(partner_id: int, step: str, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = _partner(db, partner_id)
    _partner_call(lambda: partner_svc.tick(db, p, step, bool(body.get("done")), staff.email))
    return partner_svc.describe(p, True, full=True)


@router.put("/partners/{partner_id}/status")
def partner_status(partner_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = _partner(db, partner_id)
    _partner_call(lambda: partner_svc.set_status(db, p, str(body.get("status") or ""), staff.email))
    return partner_svc.describe(p, True, full=True)


@router.post("/partners/{partner_id}/rates", status_code=201)
def partner_rate_add(partner_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = _partner(db, partner_id)
    def go():
        try:
            pence = int(body.get("price_pence"))
        except (TypeError, ValueError):
            raise partner_svc.PartnerError("Give a price.")
        return partner_svc.add_rate(db, p, body.get("service_id") or None, body.get("category") or "", pence, staff.email)
    _partner_call(go)
    return partner_svc.describe(p, True, full=True)


@router.delete("/partners/{partner_id}/rates/{rate_id}")
def partner_rate_remove(partner_id: int, rate_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = _partner(db, partner_id)
    _partner_call(lambda: partner_svc.remove_rate(db, p, rate_id, staff.email))
    return partner_svc.describe(p, True, full=True)


@router.post("/partners/{partner_id}/documents", status_code=201)
def partner_doc_add(partner_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = _partner(db, partner_id)
    _partner_call(lambda: partner_svc.add_document(db, p, body.get("title") or "", body.get("url") or "",
                                                   body.get("expires_on") or None, staff.email))
    return partner_svc.describe(p, True, full=True)


@router.delete("/partners/{partner_id}/documents/{doc_id}")
def partner_doc_remove(partner_id: int, doc_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = _partner(db, partner_id)
    _partner_call(lambda: partner_svc.remove_document(db, p, doc_id, staff.email))
    return partner_svc.describe(p, True, full=True)


@router.post("/partners/{partner_id}/log", status_code=201)
def partner_log(partner_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    p = _partner(db, partner_id)
    text = str(body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Write a note first.")
    partner_svc.note(db, p, text, staff.email)
    db.commit()
    return partner_svc.describe(p, staff.role == StaffRole.admin, full=True)


@router.post("/partners/{partner_id}/price-check")
def partner_price_check(partner_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """What one service would cost at this partner, and which rule set it (rate card, category or percentage)."""
    p = _partner(db, partner_id)
    service = db.get(Service, body.get("service_id")) if body.get("service_id") else None
    if not service:
        raise HTTPException(400, "Choose a service.")
    c = partner_svc.cost(p, service, service.price_pence)
    return c | {"list_price_pence": service.price_pence}


# Partner batches: sending items out and getting them back (services/partner_batches.py). Ops staff pack, send and
# check; costs, quotes and incident credits are for admins.

from app.models import PartnerBatch, PartnerIncident, PartnerItem, PartnerStatus  # noqa: E402
from app.services import partner_batches as batch_svc  # noqa: E402


def _batch_call(fn):
    try:
        return fn()
    except (batch_svc.BatchError, partner_svc.PartnerError) as e:
        raise HTTPException(400, str(e))


def _batch(db: Session, batch_id: int) -> PartnerBatch:
    b = db.get(PartnerBatch, batch_id)
    if not b:
        raise HTTPException(404, "Batch not found.")
    return b


def _is_admin(staff: StaffUser) -> bool:
    return staff.role == StaffRole.admin


def _pence(v, what: str) -> int | None:
    if v in (None, ""):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        raise HTTPException(400, f"Check the {what}.")


@router.get("/partner-batches")
def batches_list(status: str = "", partner_id: int | None = None, staff: StaffUser = Depends(ops),
                 db: Session = Depends(get_db)):
    q = select(PartnerBatch)
    if status == "open":
        q = q.where(PartnerBatch.status.in_(["draft", "sent"]))
    elif status:
        q = q.where(PartnerBatch.status == status)
    if partner_id:
        q = q.where(PartnerBatch.partner_id == partner_id)
    rows = db.scalars(q.order_by(PartnerBatch.id.desc()).limit(200)).all()
    suggested = batch_svc.suggest_partner(db)
    return {"batches": [batch_svc.describe(b, _is_admin(staff)) for b in rows],
            "partners": [{"id": p.id, "name": p.name, "role": p.role.value, "can_receive": partner_svc.can_receive(p)}
                         for p in db.scalars(select(Partner).where(Partner.status != PartnerStatus.ended).order_by(Partner.name))],
            "suggested_partner_id": suggested.id if suggested else None,
            "incidents": [batch_svc.describe_incident(i, _is_admin(staff)) for i in db.scalars(
                select(PartnerIncident).where(PartnerIncident.status == "open").order_by(PartnerIncident.id.desc()))],
            "due": batch_svc.due(db), "admin": _is_admin(staff)}


@router.post("/partner-batches", status_code=201)
def batch_create(body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    p = _partner(db, int(body.get("partner_id") or 0))
    b = _batch_call(lambda: batch_svc.create(db, p, staff.email, bool(body.get("express")), body.get("notes") or ""))
    return batch_svc.describe(b, _is_admin(staff), full=True)


@router.get("/partner-batches/eligible")
def batch_eligible(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    return batch_svc.eligible(db)


@router.get("/partner-batches/{batch_id}")
def batch_get(batch_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    b = _batch(db, batch_id)
    out = batch_svc.describe(b, _is_admin(staff), full=True)
    out["incidents"] = [batch_svc.describe_incident(i, _is_admin(staff)) for i in db.scalars(
        select(PartnerIncident).join(PartnerItem, PartnerIncident.item_id == PartnerItem.id)
        .where(PartnerItem.batch_id == b.id).order_by(PartnerIncident.id))]
    return out | {"admin": _is_admin(staff)}


@router.put("/partner-batches/{batch_id}")
def batch_update(batch_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    b = _batch(db, batch_id)
    _batch_call(lambda: batch_svc.update(db, b, body))
    return batch_get(batch_id, staff, db)


@router.post("/partner-batches/{batch_id}/items", status_code=201)
def batch_add_item(batch_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    b = _batch(db, batch_id)
    quote = _pence(body.get("quote_pence"), "quote") if _is_admin(staff) else None
    _, warnings = _batch_call(lambda: batch_svc.add_item(db, b, str(body.get("tag") or ""), str(body.get("bag") or ""),
                                                         body.get("instructions"), quote))
    return batch_get(batch_id, staff, db) | {"warnings": warnings}


@router.delete("/partner-batches/{batch_id}/items/{item_id}")
def batch_remove_item(batch_id: int, item_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    b = _batch(db, batch_id)
    _batch_call(lambda: batch_svc.remove_item(db, b, item_id))
    return batch_get(batch_id, staff, db)


@router.post("/partner-batches/{batch_id}/bags", status_code=201)
def batch_add_bag(batch_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    b = _batch(db, batch_id)
    _batch_call(lambda: batch_svc.add_bag(db, b, str(body.get("seal") or "")))
    return batch_get(batch_id, staff, db)


@router.post("/partner-batches/{batch_id}/send")
def batch_send(batch_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    b = _batch(db, batch_id)
    _batch_call(lambda: batch_svc.send(db, b, staff.id, staff.email))
    return batch_get(batch_id, staff, db)


@router.post("/partner-batches/{batch_id}/cancel")
def batch_cancel(batch_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    b = _batch(db, batch_id)
    _batch_call(lambda: batch_svc.cancel(db, b, staff.email))
    return batch_get(batch_id, staff, db)


@router.post("/partner-batches/{batch_id}/confirm")
def batch_confirm(batch_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    b = _batch(db, batch_id)
    count = _pence(body.get("count"), "count")
    _batch_call(lambda: batch_svc.confirm(db, b, count, staff.email))
    return batch_get(batch_id, staff, db)


@router.post("/partner-batches/{batch_id}/email")
def batch_email(batch_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.services import mailer
    b = _batch(db, batch_id)
    try:
        to = _batch_call(lambda: batch_svc.email_manifest(db, b, staff.email))
    except mailer.MailError as e:
        raise HTTPException(502, f"The email didn't send: {e}")
    return batch_get(batch_id, staff, db) | {"emailed_to": to}


@router.post("/partner-batches/{batch_id}/scan-back")
def batch_scan_back(batch_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    b = _batch(db, batch_id)
    _batch_call(lambda: batch_svc.scan_back(db, b, str(body.get("tag") or ""), staff.id, staff.name))
    return batch_get(batch_id, staff, db)


@router.post("/partner-batches/{batch_id}/items/{item_id}/refuse")
def batch_refuse(batch_id: int, item_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    b = _batch(db, batch_id)
    _batch_call(lambda: batch_svc.reject(db, b, item_id, str(body.get("reason") or ""), staff.id, staff.name))
    return batch_get(batch_id, staff, db)


@router.post("/partner-batches/{batch_id}/items/{item_id}/check")
def batch_check(batch_id: int, item_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    b = _batch(db, batch_id)
    item = _batch_call(lambda: batch_svc._item(b, item_id))
    _batch_call(lambda: batch_svc.check(db, item, bool(body.get("passed")), staff.id, staff.name,
                                        str(body.get("note") or ""), body.get("partner_fault", True) is not False))
    return batch_get(batch_id, staff, db)


@router.post("/partner-batches/{batch_id}/items/{item_id}/incident", status_code=201)
def batch_incident(batch_id: int, item_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    b = _batch(db, batch_id)
    item = _batch_call(lambda: batch_svc._item(b, item_id))
    credit = _pence(body.get("credit_pence"), "credit") if _is_admin(staff) else None
    _batch_call(lambda: batch_svc.report_incident(db, b.partner, item, str(body.get("kind") or ""),
                                                  str(body.get("description") or ""), credit, staff.id, staff.email))
    return batch_get(batch_id, staff, db)


@router.put("/partner-incidents/{incident_id}")
def incident_update(incident_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    inc = db.get(PartnerIncident, incident_id)
    if not inc:
        raise HTTPException(404, "Incident not found.")
    _batch_call(lambda: batch_svc.update_incident(db, inc, body, staff.email))
    return batch_svc.describe_incident(inc, True)


# Partner statements: what LAVE owes each partner per invoice period (services/partner_statements.py). Admins only.

from app.models import PartnerStatement  # noqa: E402
from app.services import partner_statements as stmt_svc  # noqa: E402


def _stmt_call(fn):
    try:
        return fn()
    except stmt_svc.StatementError as e:
        raise HTTPException(400, str(e))


def _stmt(db: Session, statement_id: int) -> PartnerStatement:
    st = db.get(PartnerStatement, statement_id)
    if not st:
        raise HTTPException(404, "Statement not found.")
    return st


@router.get("/partner-statements")
def statements_list(status: str = "", partner_id: int | None = None, staff: StaffUser = Depends(admin_only),
                    db: Session = Depends(get_db)):
    q = select(PartnerStatement)
    if status:
        q = q.where(PartnerStatement.status == status)
    if partner_id:
        q = q.where(PartnerStatement.partner_id == partner_id)
    today = local_now().date()
    rows = db.scalars(q.order_by(PartnerStatement.period_start.desc(), PartnerStatement.id.desc()).limit(200)).all()
    partners_out = []
    for p in db.scalars(select(Partner).where(Partner.status != PartnerStatus.prospect).order_by(Partner.name)):
        cur, last = stmt_svc.period(p, today), stmt_svc.last_complete_period(p, today)
        partners_out.append({"id": p.id, "name": p.name, "cycle": p.invoice_cycle,
                             "current": [d.isoformat() for d in cur], "last": [d.isoformat() for d in last],
                             "unbilled": len(stmt_svc.unbilled_items(db, p, today))})
    return {"statements": [stmt_svc.describe(s) for s in rows], "partners": partners_out,
            "owed_pence": sum(s.gross_pence for s in rows if s.status == "open")}


@router.post("/partner-statements", status_code=201)
def statement_draw_up(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    p = _partner(db, int(body.get("partner_id") or 0))
    try:
        start = date.fromisoformat(str(body.get("period_start") or ""))
    except ValueError:
        raise HTTPException(400, "Choose the period.")
    st = _stmt_call(lambda: stmt_svc.draw_up(db, p, start, staff.email))
    return stmt_svc.describe(st, full=True)


@router.get("/partner-statements/{statement_id}")
def statement_get(statement_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    return stmt_svc.describe(_stmt(db, statement_id), full=True)


@router.get("/partner-statements/{statement_id}/csv")
def statement_csv(statement_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from fastapi.responses import Response
    st = _stmt(db, statement_id)
    name = f"LAVE-{st.partner.name.replace(' ', '-')}-{st.ref}.csv"
    return Response(stmt_svc.csv_text(st), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/partner-statements/{statement_id}/refresh")
def statement_refresh(statement_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    st = _stmt(db, statement_id)
    st = _stmt_call(lambda: stmt_svc.draw_up(db, st.partner, st.period_start, staff.email))
    return stmt_svc.describe(st, full=True)


@router.post("/partner-statements/{statement_id}/adjustments", status_code=201)
def statement_adjust(statement_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    st = _stmt(db, statement_id)
    pence = _pence(body.get("pence"), "amount") or 0
    _stmt_call(lambda: stmt_svc.add_adjustment(db, st, str(body.get("label") or ""), pence, staff.email))
    return stmt_svc.describe(st, full=True)


@router.delete("/partner-statements/{statement_id}/adjustments/{index}")
def statement_unadjust(statement_id: int, index: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    st = _stmt(db, statement_id)
    _stmt_call(lambda: stmt_svc.remove_adjustment(db, st, index))
    return stmt_svc.describe(st, full=True)


@router.delete("/partner-statements/{statement_id}/items/{item_id}")
def statement_hold_item(statement_id: int, item_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    st = _stmt(db, statement_id)
    _stmt_call(lambda: stmt_svc.remove_item(db, st, item_id))
    return stmt_svc.describe(st, full=True)


@router.put("/partner-statements/{statement_id}/invoice")
def statement_invoice(statement_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    st = _stmt(db, statement_id)
    total = _pence(body.get("invoice_total_pence"), "invoice total")
    _stmt_call(lambda: stmt_svc.record_invoice(db, st, str(body.get("invoice_ref") or ""), total,
                                               body.get("lines") if "lines" in body else None))
    return stmt_svc.describe(st, full=True)


@router.post("/partner-statements/{statement_id}/paid")
def statement_paid(statement_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    st = _stmt(db, statement_id)
    _stmt_call(lambda: stmt_svc.mark_paid(db, st, body.get("paid_on") or None, str(body.get("ref") or ""), staff.email))
    return stmt_svc.describe(st, full=True)


@router.get("/profit")
def profit_overview(staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.services import partner_statements, profit
    out = profit.overview(db)
    if staff.role == StaffRole.admin:
        out["partner_costs"] = partner_statements.partner_costs(db)
    return out


@router.put("/profit/assumptions")
def profit_assumptions(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import profit
    try:
        profit.save_assumptions(db, body, by=staff.name)
    except (TypeError, ValueError):
        raise HTTPException(400, "Check the figures: whole pence, and percentages as numbers.")
    return profit.overview(db)


# Plan vs actual ---------------------------------------------------------------------------------------------------


def _plan_call(fn):
    from app.services import plan
    try:
        return fn()
    except plan.PlanError as e:
        raise HTTPException(400, str(e))


@router.get("/plan")
def plan_overview(staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import plan
    return plan.overview(db)


@router.post("/plan/versions")
def plan_new_version(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import plan
    _plan_call(lambda: plan.save_version(db, body.get("drivers"), body.get("bands"), body.get("name", ""),
                                         body.get("note", ""), by=staff.name))
    return plan.overview(db)


@router.post("/plan/versions/{version_id}/live")
def plan_make_live(version_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import plan
    _plan_call(lambda: plan.make_live(db, version_id))
    return plan.overview(db)


@router.post("/plan/watches")
def plan_add_watch(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import plan
    _plan_call(lambda: plan.save_watch(db, body))
    return plan.overview(db)


@router.put("/plan/watches/{watch_id}")
def plan_edit_watch(watch_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.models import PlanWatch
    from app.services import plan
    w = db.get(PlanWatch, watch_id)
    if not w:
        raise HTTPException(404, "That watch doesn't exist.")
    _plan_call(lambda: plan.save_watch(db, {**plan.describe_watch(w), **body}, w))
    return plan.overview(db)


@router.delete("/plan/watches/{watch_id}")
def plan_delete_watch(watch_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.models import PlanWatch
    from app.services import plan
    w = db.get(PlanWatch, watch_id)
    if w:
        db.delete(w)
        db.commit()
    return plan.overview(db)


@router.post("/plan/watches/check")
def plan_check_now(staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """Check every watch now (normally once a day), so a new threshold can be tried straight away."""
    from app.models import PlanWatch
    from app.services import plan
    for w in db.scalars(select(PlanWatch)):
        w.checked_on = None
    db.commit()
    sent = plan.check_watches(db)
    return {**plan.overview(db), "sent": sent}


@router.put("/plan/gate")
def plan_gate_tick(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import plan
    _plan_call(lambda: plan.tick_gate(db, body.get("key", ""), bool(body.get("done")), staff.name))
    return plan.overview(db)


@router.post("/plan/try")
def plan_try(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """A sensitivity: the live plan with some figures moved. Nothing is saved."""
    from app.services import plan
    return _plan_call(lambda: plan.try_changes(db, body.get("changes") or {}))


@router.put("/plan/bank")
def plan_bank(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import plan
    _plan_call(lambda: plan.set_bank(db, body.get("pence"), body.get("on"), staff.name))
    return plan.overview(db)


@router.put("/plan/alert-to")
def plan_alert_to(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import plan, shop
    value = ", ".join(a.strip() for a in str(body.get("alert_to", "")).replace(";", ",").split(",") if a.strip())
    if any("@" not in a for a in value.split(", ") if a):
        raise HTTPException(400, "Check the email addresses: separate them with commas.")
    shop.set_setting(db, plan.ALERT_TO_KEY, value)
    db.commit()
    return plan.overview(db)


@router.get("/area")
def area_summary(staff: StaffUser = anyone, db: Session = Depends(get_db)):
    return area_svc.summary(db)


@router.get("/area/check")
def area_check_staff(postcode: str, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    return {"postcode": area_svc.normalise(postcode), "in_zone": area_svc.in_zone(db, postcode)}


@router.post("/area")
def area_add(body: AreaAdd, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    return area_svc.add(db, body.entries, staff.email)


@router.delete("/area/{entry}", status_code=204)
def area_remove(entry: str, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    if not area_svc.remove(db, entry):
        raise HTTPException(404, "That postcode or sector isn't in the area.")


@router.get("/area/waitlist")
def area_waitlist_list(staff: StaffUser = anyone, db: Session = Depends(get_db)):
    return [{"id": w.id, "name": w.name, "email": w.email, "phone": w.phone, "postcode": w.postcode, "district": w.district,
             "services": w.services or [], "created_at": ser.iso(w.created_at)} for w in area_svc.waitlist(db)]


def _atelier(db: Session, atelier_id: int) -> AtelierLocation:
    loc = db.get(AtelierLocation, atelier_id)
    if not loc:
        raise HTTPException(404, "Atelier not found.")
    return loc


@router.get("/ateliers")
def list_ateliers(staff: StaffUser = anyone, db: Session = Depends(get_db)):
    rows = db.scalars(select(AtelierLocation).order_by(AtelierLocation.status, AtelierLocation.name)).all()
    return [atelier_svc.describe(loc, staff_view=True) for loc in rows]


@router.post("/ateliers", status_code=201)
def create_atelier(body: AtelierIn, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    loc = atelier_svc.create(db, body.model_dump(exclude_none=True, exclude={"confirm"}), staff.email)
    return atelier_svc.describe(loc, staff_view=True)


@router.patch("/ateliers/{atelier_id}")
def update_atelier(atelier_id: int, body: AtelierIn, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    loc = _atelier(db, atelier_id)
    result = atelier_svc.update(db, loc, body.model_dump(exclude_unset=True, exclude={"confirm"}), staff.email, body.confirm)
    return {**result, "atelier": atelier_svc.describe(loc, staff_view=True)}


@router.delete("/ateliers/{atelier_id}", status_code=204)
def delete_atelier(atelier_id: int, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    atelier_svc.remove(db, _atelier(db, atelier_id), staff.email)


@router.get("/ateliers/{atelier_id}/history")
def atelier_history(atelier_id: int, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    return atelier_svc.history(db, _atelier(db, atelier_id))


@router.get("/dropoffs")
def dropoffs(day: date | None = None, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    """Drop-offs booked for a day, with their bag codes and which have been checked in."""
    day = day or local_now().date()
    start, end = _day_bounds(day)
    rows = db.scalars(select(Booking).where(Booking.atelier_id.is_not(None), Booking.starts_at >= start, Booking.starts_at < end,
                                            Booking.status != BookingStatus.cancelled).order_by(Booking.starts_at)).all()
    return [ser.booking(b, True) for b in rows]


@router.post("/dropoffs/check-in")
def dropoff_check_in(body: DropOffCheckIn, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    """Scan or type a bag code (LV-7K2M9P-2). The first bag in moves the order to Received."""
    code = body.code.strip().upper()
    ref, _, n = code.rpartition("-")
    order = db.scalar(select(Order).where(Order.ref == ref)) if n.isdigit() else None
    b = next((x for x in (order.bookings if order else []) if x.atelier_id and x.status != BookingStatus.cancelled), None)
    if not b or code not in b.bag_codes:
        raise HTTPException(404, f"No booked drop-off bag {code}. Check the label, or log it as an unbooked drop-off.")
    if code not in (b.bags_checked or []):
        b.bags_checked = [*(b.bags_checked or []), code]
    if not b.checked_in_at:
        b.checked_in_at = local_now()
        b.status = BookingStatus.completed
        if order.status == OrderStatus.awaiting_collection:
            order_svc.advance(db, order, OrderStatus.collected, staff.id, note=f"Received at {b.atelier.name}")
    db.commit()
    return {**ser.booking(b, True), "all_in": len(b.bags_checked) >= b.bags}


@router.post("/dropoffs/unbooked", status_code=201)
def unbooked_dropoff(body: UnbookedDropOff, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Bags left at an atelier without a booking: logged at check-in and attached to the member."""
    client = db.get(Client, body.client_id)
    loc = _atelier(db, body.atelier_id)
    if not client:
        raise HTTPException(404, "Client not found.")
    now = local_now()
    order = Order(client_id=client.id, staff_notes=f"Unbooked drop-off at {loc.name}. {body.note}".strip(),
                  delivery_basis={"level": delivery_svc.member_level(client), "value_pence": 0})
    db.add(order)
    db.flush()
    b = Booking(client_id=client.id, order_id=order.id, kind=BookingKind.collection, mode=BookingMode.drop_off,
                window_type=WindowType.saver, atelier_id=loc.id, bags=body.bags, starts_at=now, ends_at=now,
                checked_in_at=now, status=BookingStatus.completed, fee_pence=0)
    db.add(b)
    db.flush()
    b.bags_checked = list(b.bag_codes)
    order_svc.log(db, order, OrderStatus.awaiting_collection.value, staff_id=staff.id, visible=False)
    order_svc.advance(db, order, OrderStatus.collected, staff.id, note=f"Received at {loc.name}")
    db.refresh(order)
    delivery_svc.recompute(db, order)
    db.commit()
    return ser.order(order, staff_view=True, detail=True)


@router.get("/orders/{order_id}/earliest-return")
def staff_earliest_return(order_id: int, staff: StaffUser = anyone, db: Session = Depends(get_db)):
    o = _order(db, order_id)
    first = next((b for b in o.bookings if b.kind == BookingKind.collection and b.status != BookingStatus.cancelled), None)
    if not first:
        raise HTTPException(409, "This order has no collection.")
    return bookings_svc.ready_after(db, bookings_svc.collected_by(db, first), first.address.postcode if first.address else None)


@router.post("/orders/{order_id}/return", status_code=201)
def staff_book_return(order_id: int, body: ReturnRequest, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Book the return for an order (e.g. once longer items are ready). The single charge is recalculated."""
    o = _order(db, order_id)
    address = db.get(Address, body.address_id)
    if not address or address.client_id != o.client_id:
        raise HTTPException(404, "Address not found.")
    bookings_svc.book_return(db, o, (body.slot.template_id, body.slot.day), address, enforce_routes=False)
    db.commit()
    db.refresh(o)
    return ser.order(o, staff_view=True, detail=True)


# LAVE account credit

@router.get("/clients/{client_id}/credit")
def client_credit(client_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.services import billing
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found.")
    return {"balance_pence": billing.credit_balance(db, c), "history": billing.credit_history(db, c)}


@router.post("/clients/{client_id}/credit/refund")
def refund_client_credit(client_id: int, body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    """The client asked for their account credit back on their card."""
    from app.services import billing
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found.")
    amount = int(body.get("amount_pence") or billing.credit_balance(db, c))
    refunded = billing.refund_credit(db, c, amount, staff.email)
    return {"refunded_pence": refunded, "balance_pence": billing.credit_balance(db, c)}


@router.put("/credit-expiry")
def put_credit_expiry(body: dict, staff: StaffUser = Depends(admin_only), db: Session = Depends(get_db)):
    from app.services import billing
    days = body.get("days")
    billing.set_credit_expiry_days(db, int(days) if days not in (None, "", 0, "0") else None)
    return {"days": billing.credit_expiry_days(db)}


# Members' experience: what's coming up, birthday gestures, and what members have told us

@router.get("/coming-up")
def coming_up(days: int = 14, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.services import members
    return members.upcoming(db, days=max(1, min(days, 60)))


@router.post("/gestures/{gesture_id}")
def decide_gesture(gesture_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.models import ClientGesture
    from app.services import members
    g = db.get(ClientGesture, gesture_id)
    if not g:
        raise HTTPException(404, "Not found.")
    return members.describe(members.decide(db, g, str(body.get("action")), staff.name, body))


@router.get("/clients/{client_id}/about")
def client_about(client_id: int, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    from app.services import members
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found.")
    return members.about(db, c)


@router.put("/clients/{client_id}/about")
def save_client_about(client_id: int, body: dict, staff: StaffUser = Depends(ops), db: Session = Depends(get_db)):
    """Staff record what a member tells them on a call or at a handover."""
    from app.services import members
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(404, "Client not found.")
    return members.save_about(db, c, {**members.about(db, c), **body}, by_member=False)


@router.post("/sms/test")
def test_text(body: dict, staff: StaffUser = Depends(admin_only)):
    """Admin → Settings → Collection & delivery: send a test text to check Twilio is set up."""
    from app.services import sms
    problem = sms.send_explained(str(body.get("phone") or ""), "LAVE: this is a test text from LAVE OS. Texts are working.")
    if problem:
        raise HTTPException(502, problem)
    return {"sent_to": sms.uk_mobile(str(body.get("phone")))}
