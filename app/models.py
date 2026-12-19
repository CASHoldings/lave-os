"""LAVE OS data model.

Money is stored as integer pence. Times are stored as naive datetimes in the
atelier's local time (Europe/London), because slots are a local-time concept.
"""
import enum
import secrets
from datetime import date, datetime, time

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    false,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def new_ref(prefix: str) -> str:
    # Unambiguous characters only: these are read aloud on the phone and written on tags.
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return prefix + "-" + "".join(secrets.choice(alphabet) for _ in range(6))


class StaffRole(str, enum.Enum):
    admin = "admin"
    operator = "operator"
    driver = "driver"


class WindowType(str, enum.Enum):
    hour = "hour"    # 1-hour window, paid
    saver = "saver"  # wider window, cheaper


class BookingKind(str, enum.Enum):
    collection = "collection"
    delivery = "delivery"


class BookingMode(str, enum.Enum):
    lave_collects = "lave_collects"  # driver visits the client's address
    drop_off = "drop_off"            # client brings / collects at the atelier


class BookingStatus(str, enum.Enum):
    scheduled = "scheduled"
    en_route = "en_route"
    completed = "completed"
    missed = "missed"
    cancelled = "cancelled"


class OrderStatus(str, enum.Enum):
    awaiting_collection = "awaiting_collection"
    collected = "collected"
    # Something in the reviewed order differs from the booking: on hold until staff have called the client.
    awaiting_customer_call = "awaiting_customer_call"
    inspected = "inspected"
    in_care = "in_care"
    quality_check = "quality_check"
    ready = "ready"
    out_for_delivery = "out_for_delivery"
    delivered = "delivered"
    cancelled = "cancelled"


class ItemStatus(str, enum.Enum):
    received = "received"
    inspected = "inspected"
    in_care = "in_care"
    quality_check = "quality_check"
    ready = "ready"
    returned = "returned"
    in_vault = "in_vault"


class PaymentStatus(str, enum.Enum):
    unpaid = "unpaid"
    paid = "paid"
    failed = "failed"
    refunded = "refunded"
    waived = "waived"


class MembershipPlan(str, enum.Enum):
    essence = "essence"
    elevate = "elevate"
    eclat = "eclat"


class MembershipStatus(str, enum.Enum):
    pending = "pending"
    active = "active"
    past_due = "past_due"
    cancelled = "cancelled"


class VaultStatus(str, enum.Enum):
    stored = "stored"
    retrieval_requested = "retrieval_requested"
    retrieved = "retrieved"


class ServiceCategory(str, enum.Enum):
    clean = "clean"
    press = "press"
    refresh = "refresh"
    preserve = "preserve"
    vault = "vault"
    repair = "repair"


class Timestamped:
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class StaffUser(Timestamped, Base):
    __tablename__ = "staff_users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[StaffRole] = mapped_column(Enum(StaffRole), default=StaffRole.operator)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Two-step sign-in (services/two_step.py): the authenticator secret, when it was turned on, the last code step
    # used (so a code works once), and hashes of the unused recovery codes.
    totp_secret: Mapped[str | None] = mapped_column(String(64))
    totp_enabled_at: Mapped[datetime | None] = mapped_column(DateTime)
    totp_last_step: Mapped[int] = mapped_column(Integer, default=0)
    recovery_codes: Mapped[list] = mapped_column(JSON, default=list)


class Client(Timestamped, Base):
    __tablename__ = "clients"
    id: Mapped[int] = mapped_column(primary_key=True)
    wp_user_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    first_name: Mapped[str] = mapped_column(String(120), default="")
    last_name: Mapped[str] = mapped_column(String(120), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    # Care preferences, e.g. {"shirts": "hung", "starch": "light", "fragrance": "unscented"}
    preferences: Mapped[dict] = mapped_column(JSON, default=dict)
    staff_notes: Mapped[str] = mapped_column(Text, default="")
    stripe_customer_id: Mapped[str | None] = mapped_column(String(64))
    has_card_on_file: Mapped[bool] = mapped_column(Boolean, default=False)
    # Website sign-in. Clients who arrive through WordPress or are created by staff have no password.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    # "Tell us about you" (members, all optional; services/members.py). Birthday is day and month only, no year.
    birthday_day: Mapped[int | None] = mapped_column(Integer)
    birthday_month: Mapped[int | None] = mapped_column(Integer)
    about: Mapped[dict] = mapped_column(JSON, default=dict)
    about_completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Data rights (services/privacy.py): when they asked us to delete their account, and when we did.
    deletion_requested_at: Mapped[datetime | None] = mapped_column(DateTime)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Referrals (services/journey.py): this client's invite code, who invited them, and when the inviter was thanked.
    referral_code: Mapped[str | None] = mapped_column(String(16), unique=True)
    referred_by_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    referral_rewarded_at: Mapped[datetime | None] = mapped_column(DateTime)
    # No more check-in emails (allowance, upgrade and win-back notes). Order and booking emails still go.
    nudges_off: Mapped[bool] = mapped_column(Boolean, default=False)

    addresses: Mapped[list["Address"]] = relationship(back_populates="client", cascade="all, delete-orphan")
    membership: Mapped["Membership | None"] = relationship(back_populates="client", uselist=False)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip() or self.email


class Address(Timestamped, Base):
    __tablename__ = "addresses"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    label: Mapped[str] = mapped_column(String(60), default="Home")
    line1: Mapped[str] = mapped_column(String(200))
    line2: Mapped[str] = mapped_column(String(200), default="")
    city: Mapped[str] = mapped_column(String(100), default="London")
    postcode: Mapped[str] = mapped_column(String(12))
    instructions: Mapped[str] = mapped_column(Text, default="")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)

    client: Mapped[Client] = relationship(back_populates="addresses")

    def one_line(self) -> str:
        parts = [self.line1, self.line2, self.city, self.postcode]
        return ", ".join(p for p in parts if p)


class Membership(Timestamped, Base):
    __tablename__ = "memberships"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), unique=True)
    plan: Mapped[MembershipPlan] = mapped_column(Enum(MembershipPlan))
    status: Mapped[MembershipStatus] = mapped_column(Enum(MembershipStatus), default=MembershipStatus.pending)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(64))
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime)
    billing_interval: Mapped[str | None] = mapped_column(String(8))  # "month" or "year"
    # Paused: no charges and no member benefits until resumes_at (or until resumed by hand).
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    resumes_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Founding members: 1, 2, 3… for the first members, up to the founding cap (services/journey.py).
    founding_number: Mapped[int | None] = mapped_column(Integer, unique=True)

    client: Mapped[Client] = relationship(back_populates="membership")

    @property
    def is_active(self) -> bool:
        return self.status == MembershipStatus.active and not self.paused

    @property
    def effective_status(self) -> str:
        return "paused" if self.status == MembershipStatus.active and self.paused else self.status.value


class Service(Timestamped, Base):
    """The price list. Staff pick from it when itemising an order; services with show_online appear on the website."""
    __tablename__ = "services"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[ServiceCategory] = mapped_column(Enum(ServiceCategory))
    unit: Mapped[str] = mapped_column(String(20), default="item")
    price_pence: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    # Website catalogue
    show_online: Mapped[bool] = mapped_column(Boolean, default=False)
    slug: Mapped[str | None] = mapped_column(String(160), unique=True)
    image: Mapped[str] = mapped_column(String(400), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    # Menu items the service is listed under, e.g. ["women"] or ["children"].
    collections: Mapped[list] = mapped_column(JSON, default=list)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    # Note for the founder about something to check on this listing.
    review_note: Mapped[str] = mapped_column(Text, default="")

    # Product repository (the full price list, edited in /admin → Products or imported from the pricing sheet).
    product_category: Mapped[str] = mapped_column(String(80), default="")  # e.g. "Coats"; blank for legacy services
    sale_mode: Mapped[str] = mapped_column(String(20), default="single")  # pack | single_or_pack | single | quote | per_m2 | per_kg
    service_type: Mapped[str] = mapped_column(String(40), default="")  # Dry clean, Wash & press, Alteration…
    cost_pence: Mapped[int | None] = mapped_column(Integer)  # what processing costs LAVE (SoFresh); blank until known
    price_basis: Mapped[str] = mapped_column(String(60), default="")
    internal_notes: Mapped[str] = mapped_column(Text, default="")
    sort: Mapped[int] = mapped_column(Integer, default=0)
    # A retired website listing points at the repository item that replaced it (for redirects).
    replaced_by_id: Mapped[int | None] = mapped_column(Integer)

    @property
    def title(self) -> str:
        """The name without the SEO tail after the dash."""
        return self.name.split(" – ")[0].strip()


class SlotTemplate(Base):
    """Recurring weekly capacity. weekday: 0 = Monday."""
    __tablename__ = "slot_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    weekday: Mapped[int] = mapped_column(Integer)
    start: Mapped[time] = mapped_column(Time)
    end: Mapped[time] = mapped_column(Time)
    window_type: Mapped[WindowType] = mapped_column(Enum(WindowType))
    mode: Mapped[BookingMode] = mapped_column(Enum(BookingMode), default=BookingMode.lave_collects)
    capacity: Mapped[int] = mapped_column(Integer, default=4)
    fee_pence: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class MemberSlot(Timestamped, Base):
    """A member's usual collection: the same window on their zone's route day, every week (Elevate, Éclat) or every
    other week (Essence), from `first_day`. Members confirm or skip by 6pm the day before; no reply means collect."""
    __tablename__ = "member_slots"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"), unique=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("slot_templates.id"))
    address_id: Mapped[int] = mapped_column(ForeignKey("addresses.id"))
    first_day: Mapped[date] = mapped_column(Date)
    every_weeks: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    client: Mapped["Client"] = relationship()
    template: Mapped[SlotTemplate] = relationship()
    address: Mapped["Address"] = relationship()


class SlotHold(Base):
    """A collection or return slot kept for someone for an hour while they shop (Stanley, 14 Dec 2026: "slot is
    held for an hour from selection", like a supermarket delivery slot). Counts against the slot's capacity until it
    expires or turns into a booking. token is the visitor's lave_hold cookie."""
    __tablename__ = "slot_holds"
    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(64), index=True)
    leg: Mapped[str] = mapped_column(String(12))  # collection | delivery
    template_id: Mapped[int] = mapped_column(ForeignKey("slot_templates.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class SlotBlackout(Base):
    __tablename__ = "slot_blackouts"
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, unique=True)
    reason: Mapped[str] = mapped_column(String(200), default="")


class Order(Timestamped, Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(String(12), unique=True, default=lambda: new_ref("LV"))
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"))
    status: Mapped[OrderStatus] = mapped_column(Enum(OrderStatus), default=OrderStatus.awaiting_collection)
    # What the client told us is in the bag, e.g. ["clean", "press"] plus free text.
    requested_services: Mapped[list] = mapped_column(JSON, default=list)
    # Wardrobe pieces the client said they're sending (ids of WardrobeItem).
    requested_wardrobe: Mapped[list] = mapped_column(JSON, default=list)
    # What the client said they're sending, from their price-list estimate (a snapshot; staff confirm after inspection).
    requested_items: Mapped[list] = mapped_column(JSON, default=list)
    estimate_pence: Mapped[int | None] = mapped_column(Integer)
    client_notes: Mapped[str] = mapped_column(Text, default="")
    staff_notes: Mapped[str] = mapped_column(Text, default="")
    fees_pence: Mapped[int] = mapped_column(Integer, default=0)
    # How the collection & delivery charge was set at booking (membership level then, one-hour leg, estimate);
    # see services/delivery.py. "manual" once staff override the charge by hand.
    delivery_basis: Mapped[dict] = mapped_column(JSON, default=dict)
    # Paid at booking and after review (OrderPayment), account credit used at booking, and credit given back after
    # review (ClientCredit). balance_pence is what's still owed (negative: what we owe the client).
    credit_used_pence: Mapped[int] = mapped_column(Integer, default=0)
    credited_pence: Mapped[int] = mapped_column(Integer, default=0)
    call_notes: Mapped[str] = mapped_column(Text, default="")  # what was agreed with the client on the phone
    # Orders with pieces outside the 48-hour promise: "together" (one return when all is ready) or "split".
    return_preference: Mapped[str] = mapped_column(String(10), default="")
    discount_pence: Mapped[int] = mapped_column(Integer, default=0)
    # Minimum order (items) for this booking: home collection or drop-off, set at booking (0: none, e.g. curated packs
    # or set by staff). Once counted, items under it are topped up to it (minimum_top_up_pence).
    minimum_pence: Mapped[int] = mapped_column(Integer, default=0)
    payment_status: Mapped[PaymentStatus] = mapped_column(Enum(PaymentStatus), default=PaymentStatus.unpaid)
    stripe_payment_intent_id: Mapped[str | None] = mapped_column(String(64))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime)

    client: Mapped[Client] = relationship()
    items: Mapped[list["Garment"]] = relationship(back_populates="order", cascade="all, delete-orphan", order_by="Garment.id")
    bookings: Mapped[list["Booking"]] = relationship(back_populates="order", order_by="Booking.starts_at")
    events: Mapped[list["OrderEvent"]] = relationship(back_populates="order", cascade="all, delete-orphan", order_by="OrderEvent.id")
    payments: Mapped[list["OrderPayment"]] = relationship(cascade="all, delete-orphan", order_by="OrderPayment.id")

    @property
    def items_total_pence(self) -> int:
        return sum(i.price_pence for i in self.items)

    @property
    def minimum_top_up_pence(self) -> int:
        """What's added to bring counted items up to the minimum order. Nothing until the items are counted."""
        # Items covered by the membership allowance count towards the minimum at the value covered.
        covered = sum(i.allowance_pence or 0 for i in self.items)
        return max(0, (self.minimum_pence or 0) - self.items_total_pence - covered) if self.items else 0

    @property
    def missed_visits_pence(self) -> int:
        """Charges for missed visits on this order (bookings.record_missed)."""
        return sum(b.missed_fee_pence for b in self.bookings)

    @property
    def total_pence(self) -> int:
        return max(0, self.items_total_pence + self.minimum_top_up_pence + self.fees_pence + self.missed_visits_pence
                   - self.discount_pence)

    @property
    def paid_pence(self) -> int:
        # Refunds of account credit come out of the client's credit, not the order.
        return sum(p.amount_pence for p in self.payments if p.status == "succeeded" and p.kind != "refund")

    @property
    def expected_total_pence(self) -> int:
        """The counted total once the atelier has itemised the order; until then, what was booked."""
        items = self.items_total_pence if self.items else sum(
            line["unit_pence"] * line["qty"] for line in self.requested_items or [] if not line.get("priced_later"))
        return max(0, items + self.minimum_top_up_pence + self.fees_pence + self.missed_visits_pence - self.discount_pence)

    @property
    def balance_pence(self) -> int:
        return self.expected_total_pence - self.paid_pence - self.credit_used_pence + self.credited_pence


class Booking(Timestamped, Base):
    __tablename__ = "bookings"
    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(String(12), unique=True, default=lambda: new_ref("BK"))
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    template_id: Mapped[int | None] = mapped_column(ForeignKey("slot_templates.id", ondelete="SET NULL"))
    kind: Mapped[BookingKind] = mapped_column(Enum(BookingKind))
    mode: Mapped[BookingMode] = mapped_column(Enum(BookingMode))
    window_type: Mapped[WindowType] = mapped_column(Enum(WindowType))
    address_id: Mapped[int | None] = mapped_column(ForeignKey("addresses.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    fee_pence: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[BookingStatus] = mapped_column(Enum(BookingStatus), default=BookingStatus.scheduled)
    driver_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id"))
    notes: Mapped[str] = mapped_column(Text, default="")
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime)  # the evening-before reminder (notices.py)
    on_the_way_sent_at: Mapped[datetime | None] = mapped_column(DateTime)  # "your driver is on the way" (notices.py)
    # Atelier drop-offs (members): where, how many bags (labelled <ref>-1, <ref>-2…), and which have been checked in.
    atelier_id: Mapped[int | None] = mapped_column(ForeignKey("atelier_locations.id"))
    bags: Mapped[int] = mapped_column(Integer, default=0)
    bags_checked: Mapped[list] = mapped_column(JSON, default=list)
    checked_in_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Each time we couldn't complete this visit: [{"at": iso, "fee_pence": n}] (Terms, 10: a customer's first missed
    # visit in any 12 months is rebooked free; after that each one is charged). See bookings.record_missed.
    missed_log: Mapped[list] = mapped_column(JSON, default=list)
    # A member's usual collection (services/standing.py): the slot it came from, when we asked "bag ready?", and the
    # answer ("yes" or "skip"; no answer counts as yes, Stanley 15 Dec 2026).
    standing_slot_id: Mapped[int | None] = mapped_column(ForeignKey("member_slots.id", ondelete="SET NULL"))
    standing_asked_at: Mapped[datetime | None] = mapped_column(DateTime)
    member_reply: Mapped[str] = mapped_column(String(8), default="", server_default="")
    # The route the evening before (services/route_plan.py): the stop's place in the day's run, the one-hour arrival
    # window we tell the customer, and when we told them it and that the driver was two stops away.
    route_order: Mapped[int | None] = mapped_column(Integer)
    eta_from: Mapped[datetime | None] = mapped_column(DateTime)
    eta_to: Mapped[datetime | None] = mapped_column(DateTime)
    eta_sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    near_sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    # A partner building resident's visit: collected from, and returned to, the concierge desk (routes.py buildings).
    leave_at_concierge: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())

    client: Mapped[Client] = relationship()
    order: Mapped[Order | None] = relationship(back_populates="bookings")
    address: Mapped[Address | None] = relationship()
    driver: Mapped[StaffUser | None] = relationship()
    atelier: Mapped["AtelierLocation | None"] = relationship()

    @property
    def missed_fee_pence(self) -> int:
        return sum(m.get("fee_pence", 0) for m in self.missed_log or [])

    @property
    def bag_codes(self) -> list[str]:
        """LV-7K2M9P-1, LV-7K2M9P-2…: the order reference the member sees, plus the bag number."""
        ref = self.order.ref if self.order else self.ref
        return [f"{ref}-{n}" for n in range(1, (self.bags or 0) + 1)]


class Garment(Timestamped, Base):
    """One physical item, tagged at intake and tracked through the atelier."""
    __tablename__ = "garments"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"))
    tag_code: Mapped[str] = mapped_column(String(20), unique=True)
    service_id: Mapped[int | None] = mapped_column(ForeignKey("services.id"))
    description: Mapped[str] = mapped_column(String(200))
    brand: Mapped[str] = mapped_column(String(80), default="")
    colour: Mapped[str] = mapped_column(String(60), default="")
    fibre: Mapped[str] = mapped_column(String(80), default="")
    condition_notes: Mapped[str] = mapped_column(Text, default="")
    price_pence: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[ItemStatus] = mapped_column(Enum(ItemStatus), default=ItemStatus.received)
    send_to_vault: Mapped[bool] = mapped_column(Boolean, default=False)
    # The piece in the client's Wardrobe this garment is; the same coat cleaned twice shares one Wardrobe item.
    wardrobe_item_id: Mapped[int | None] = mapped_column(ForeignKey("wardrobe_items.id", ondelete="SET NULL"), index=True)
    # Covered by the member's monthly allowance (services/allowance.py): "bag", "repair" or "bedding", and how much of
    # the list price was covered. price_pence is what the member pays after that.
    allowance_kind: Mapped[str] = mapped_column(String(12), default="", server_default="")
    allowance_pence: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    order: Mapped[Order] = relationship(back_populates="items")
    service: Mapped[Service | None] = relationship()
    photos: Mapped[list["GarmentPhoto"]] = relationship(cascade="all, delete-orphan", order_by="GarmentPhoto.id")


class GarmentPhoto(Base):
    """A photo of a piece, usually taken when it arrives: its condition on record, for staff and the client only.
    The file is in photo storage under garments/, which the public /media/ address never serves."""
    __tablename__ = "garment_photos"
    id: Mapped[int] = mapped_column(primary_key=True)
    garment_id: Mapped[int] = mapped_column(ForeignKey("garments.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))  # garments/202611-<random>.jpg
    taken_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class OrderEvent(Base):
    """Audit trail and the timeline clients see."""
    __tablename__ = "order_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"))
    garment_id: Mapped[int | None] = mapped_column(ForeignKey("garments.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(Text, default="")
    visible_to_client: Mapped[bool] = mapped_column(Boolean, default=True)
    staff_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id"))
    at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    order: Mapped[Order] = relationship(back_populates="events")


class VaultItem(Timestamped, Base):
    __tablename__ = "vault_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id"))
    garment_id: Mapped[int | None] = mapped_column(ForeignKey("garments.id", ondelete="SET NULL"), unique=True)
    tag_code: Mapped[str] = mapped_column(String(20), unique=True)
    description: Mapped[str] = mapped_column(String(200))
    location: Mapped[str] = mapped_column(String(60), default="")  # e.g. "R3-S2-B14"
    season: Mapped[str] = mapped_column(String(20), default="")
    status: Mapped[VaultStatus] = mapped_column(Enum(VaultStatus), default=VaultStatus.stored)
    stored_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    retrieval_booking_id: Mapped[int | None] = mapped_column(ForeignKey("bookings.id", ondelete="SET NULL"))
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime)

    client: Mapped[Client] = relationship()
    retrieval_booking: Mapped[Booking | None] = relationship()


class ProcessedWebhook(Base):
    __tablename__ = "processed_webhooks"
    __table_args__ = (UniqueConstraint("event_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[str] = mapped_column(String(80))
    at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class OrderFeedback(Base):
    """"How did we do?" after delivery: asked once per order, answered with a score from 1 to 5 and a note."""
    __tablename__ = "order_feedback"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), unique=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(32), default=lambda: secrets.token_urlsafe(16))
    asked_at: Mapped[datetime] = mapped_column(DateTime)
    score: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text, default="")
    answered_at: Mapped[datetime | None] = mapped_column(DateTime)

    order: Mapped["Order"] = relationship()
    client: Mapped["Client"] = relationship()


class ClientNudge(Base):
    """A check-in email sent once: kind (allowance, upgrade, winback-30…) and the period it was for."""
    __tablename__ = "client_nudges"
    __table_args__ = (UniqueConstraint("client_id", "kind", "period"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    period: Mapped[str] = mapped_column(String(30), default="")
    sent_at: Mapped[datetime] = mapped_column(DateTime)


class RateLimitHit(Base):
    """One counted attempt (a sign-in, a form sent) for the rate limits in app.services.accounts. Kept a day at most."""
    __tablename__ = "rate_limit_hits"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(320), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, index=True)  # UTC, naive


class WaitlistEntry(Base):
    """Sign-ups from the Apothecary waitlist until products go on sale."""
    __tablename__ = "waitlist_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str] = mapped_column(String(120))
    surname: Mapped[str] = mapped_column(String(120), default="")
    email: Mapped[str] = mapped_column(String(255), unique=True)
    source: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # Set when we emailed them that the Apothecary opened.
    notified_at: Mapped[datetime | None] = mapped_column(DateTime)


class NewsletterSignup(Base):
    """Emails from the sign-up box. Kept here as well as in Klaviyo, so none are lost if Klaviyo isn't set up or is down."""
    __tablename__ = "newsletter_signups"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    page: Mapped[str] = mapped_column(String(200), default="")  # where they signed up
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    sent_to_klaviyo_at: Mapped[datetime | None] = mapped_column(DateTime)
    klaviyo_error: Mapped[str] = mapped_column(String(300), default="")


class LoginToken(Base):
    """Single-use emailed links: sign in, verify an email, or reset a password. Only the hash is stored."""
    __tablename__ = "login_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    purpose: Mapped[str] = mapped_column(String(20))  # "signin" | "verify" | "reset"
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class WardrobeItem(Timestamped, Base):
    """A piece the client has had cared for by LAVE: their virtual wardrobe, for booking the same care again."""
    __tablename__ = "wardrobe_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    colour: Mapped[str] = mapped_column(String(60), default="")
    brand: Mapped[str] = mapped_column(String(80), default="")
    fibre: Mapped[str] = mapped_column(String(80), default="")
    service_id: Mapped[int | None] = mapped_column(ForeignKey("services.id", ondelete="SET NULL"))
    # Clients can hide pieces they no longer own.
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)

    service: Mapped[Service | None] = relationship()
    garments: Mapped[list[Garment]] = relationship(foreign_keys=[Garment.wardrobe_item_id], order_by=Garment.id)


class Pack(Timestamped, Base):
    """A mixed pack of repository items, priced as the sum of its items (no discounts)."""
    __tablename__ = "packs"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20), default="themed")  # starter | themed
    note: Mapped[str] = mapped_column(Text, default="")  # who it's for / when it sells
    summary: Mapped[str] = mapped_column(Text, default="")  # client-facing description
    items: Mapped[list] = mapped_column(JSON, default=list)  # [{"service_id": 12, "qty": 3}]
    months: Mapped[list] = mapped_column(JSON, default=list)  # months it's in season (1-12); empty = all year
    image: Mapped[str] = mapped_column(String(400), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    show_online: Mapped[bool] = mapped_column(Boolean, default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class SiteSetting(Base):
    """Small switches the founder controls from /admin, e.g. whether the Apothecary is selling."""
    __tablename__ = "site_settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class Product(Timestamped, Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    summary: Mapped[str] = mapped_column(Text, default="")
    image: Mapped[str] = mapped_column(String(400), default="")
    # Where it appears in the Apothecary menu, e.g. ("wash", "detergents").
    menu_sub: Mapped[str] = mapped_column(String(60), default="")
    menu_item: Mapped[str] = mapped_column(String(60), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)

    variants: Mapped[list["ProductVariant"]] = relationship(back_populates="product", cascade="all, delete-orphan",
                                                             order_by="ProductVariant.price_pence")


class ProductVariant(Base):
    __tablename__ = "product_variants"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    sku: Mapped[str] = mapped_column(String(60), unique=True)
    size: Mapped[str] = mapped_column(String(60))
    scent: Mapped[str] = mapped_column(String(60), default="")
    price_pence: Mapped[int] = mapped_column(Integer)
    stock: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    product: Mapped[Product] = relationship(back_populates="variants")

    @property
    def label(self) -> str:
        return " · ".join(p for p in [self.size, self.scent] if p)


class ShopOrderStatus(str, enum.Enum):
    pending_payment = "pending_payment"
    paid = "paid"
    dispatched = "dispatched"
    collected = "collected"
    cancelled = "cancelled"


class ShopOrder(Timestamped, Base):
    __tablename__ = "shop_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(String(12), unique=True, default=lambda: new_ref("AP"))
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    email: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[ShopOrderStatus] = mapped_column(Enum(ShopOrderStatus), default=ShopOrderStatus.pending_payment)
    fulfilment: Mapped[str] = mapped_column(String(20), default="delivery")  # "delivery" | "collect"
    subtotal_pence: Mapped[int] = mapped_column(Integer, default=0)
    shipping_pence: Mapped[int] = mapped_column(Integer, default=0)
    total_pence: Mapped[int] = mapped_column(Integer, default=0)
    shipping_address: Mapped[dict] = mapped_column(JSON, default=dict)
    stripe_session_id: Mapped[str | None] = mapped_column(String(120))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime)
    tracking: Mapped[str] = mapped_column(String(120), default="")
    # Secret in the confirmation link, so only the buyer can see their order page.
    view_key: Mapped[str] = mapped_column(String(32), default=lambda: secrets.token_urlsafe(16))
    # Set when payment arrived for more than was left in stock (two buyers of the last item at once).
    stock_issue: Mapped[str] = mapped_column(Text, default="")
    # While unpaid, its items are held for this buyer until then (atelier-local time); Stripe's payment page closes first.
    hold_until: Mapped[datetime | None] = mapped_column(DateTime)

    lines: Mapped[list["ShopOrderLine"]] = relationship(back_populates="order", cascade="all, delete-orphan")
    client: Mapped[Client | None] = relationship()


class ShopOrderLine(Base):
    __tablename__ = "shop_order_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("shop_orders.id", ondelete="CASCADE"), index=True)
    variant_id: Mapped[int | None] = mapped_column(ForeignKey("product_variants.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(160))
    variant_label: Mapped[str] = mapped_column(String(160), default="")
    unit_price_pence: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)

    order: Mapped[ShopOrder] = relationship(back_populates="lines")


class PostStatus(str, enum.Enum):
    draft = "draft"
    published = "published"


class Post(Timestamped, Base):
    """THREAD by LAVE journal posts, events and press, written in /admin."""
    __tablename__ = "posts"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(160), unique=True)
    kind: Mapped[str] = mapped_column(String(20), default="thread")  # "thread" | "event" | "press"
    title: Mapped[str] = mapped_column(String(200))
    excerpt: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")  # Markdown
    cover_image: Mapped[str] = mapped_column(String(400), default="")
    status: Mapped[PostStatus] = mapped_column(Enum(PostStatus), default=PostStatus.draft)
    published_at: Mapped[datetime | None] = mapped_column(DateTime)
    author: Mapped[str] = mapped_column(String(120), default="LAVE")
    # Events (LAVE Experiences)
    event_starts_at: Mapped[datetime | None] = mapped_column(DateTime)
    event_location: Mapped[str] = mapped_column(String(200), default="")
    event_theme: Mapped[str] = mapped_column(String(40), default="")  # "lifestyle" | "sport" | ...
    members_only: Mapped[bool] = mapped_column(Boolean, default=False)
    event_ends_at: Mapped[datetime | None] = mapped_column(DateTime)  # a run of days, or when an evening ends
    event_note: Mapped[str] = mapped_column(String(400), default="")  # e.g. "6.30pm to 8pm. £15 for guests."
    event_link: Mapped[str] = mapped_column(String(400), default="")  # where "Book now" goes; else the event's page
    event_link_label: Mapped[str] = mapped_column(String(60), default="")
    event_audiences: Mapped[list] = mapped_column(JSON, default=list)  # e.g. ["founders", "professionals"]; [] = everyone
    # The event's own page (services/experiences.py). Optional: sections without text don't show.
    event_price: Mapped[str] = mapped_column(String(160), default="")  # "Included with your membership", "£25 a guest"
    event_capacity: Mapped[int] = mapped_column(Integer, default=0)  # places; 0 = no limit, and no count shown
    event_places_each: Mapped[int] = mapped_column(Integer, default=1)  # how many places one member may reserve
    event_address: Mapped[str] = mapped_column(String(300), default="")  # the full address, under the location's name
    event_address_private: Mapped[bool] = mapped_column(Boolean, default=False)  # shown only to confirmed guests
    event_included: Mapped[str] = mapped_column(Text, default="")  # one item a line
    event_bring: Mapped[str] = mapped_column(Text, default="")  # what to bring or wear, one a line
    event_timings: Mapped[str] = mapped_column(Text, default="")  # "6.30pm  Arrival", one a line
    event_good_to_know: Mapped[str] = mapped_column(Text, default="")  # accessibility, children, guests: one a line
    event_quote: Mapped[str] = mapped_column(String(300), default="")
    event_second_image: Mapped[str] = mapped_column(String(400), default="")
    event_host_name: Mapped[str] = mapped_column(String(120), default="")
    event_host_bio: Mapped[str] = mapped_column(String(400), default="")
    event_host_image: Mapped[str] = mapped_column(String(400), default="")
    # Press
    outlet: Mapped[str] = mapped_column(String(120), default="")
    external_url: Mapped[str] = mapped_column(String(400), default="")


class EventReservation(Base):
    """A client's place at a LAVE Experience. Confirmed while there's room, otherwise on the waiting list; a place
    given up goes to the first on the list (services/experiences.py)."""
    __tablename__ = "event_reservations"
    __table_args__ = (UniqueConstraint("post_id", "client_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    places: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(12), default="confirmed")  # confirmed | waitlist | cancelled
    note: Mapped[str] = mapped_column(String(300), default="")  # e.g. a dietary need, from the client
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime)
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Set by staff from the guest list once the event has started: True came, False didn't, None not marked yet.
    attended: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    attendance_marked_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Added by staff at the door for a guest who came without reserving (always confirmed and attended).
    walk_in: Mapped[bool] = mapped_column(Boolean, default=False)

    post: Mapped["Post"] = relationship()
    client: Mapped[Client] = relationship()


class PageContent(Timestamped, Base):
    """Editable text for LAVEWorld pages (Story, Impact, Connect), keyed by URL path."""
    __tablename__ = "page_contents"
    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(String(200), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    intro: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")  # Markdown
    image: Mapped[str] = mapped_column(String(400), default="")
    published: Mapped[bool] = mapped_column(Boolean, default=False)


class ContactMessage(Base):
    """Messages sent from the website contact form."""
    __tablename__ = "contact_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(255))
    topic: Mapped[str] = mapped_column(String(60), default="")
    message: Mapped[str] = mapped_column(Text)
    handled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class SiteContent(Base):
    """Editable website content (page wording, menus, plans, footer), one JSON document per key."""
    __tablename__ = "site_content"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    updated_by: Mapped[str] = mapped_column(String(120), default="")


class Media(Base):
    """The image library: files uploaded in /admin or copied from the old WordPress site."""
    __tablename__ = "media"
    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(String(400), unique=True)
    filename: Mapped[str] = mapped_column(String(200), default="")
    alt: Mapped[str] = mapped_column(String(300), default="")
    source_url: Mapped[str] = mapped_column(String(600), default="")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AtelierLocation(Timestamped, Base):
    """A LAVE atelier where members can drop items off (services/ateliers.py). Retired, never deleted, once used."""
    __tablename__ = "atelier_locations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    address: Mapped[str] = mapped_column(String(300), default="")
    postcode: Mapped[str] = mapped_column(String(12), default="")
    map_link: Mapped[str] = mapped_column(String(500), default="")
    access_instructions: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(10), default="active")  # active | paused | retired
    available_from: Mapped[date | None] = mapped_column(Date)
    available_to: Mapped[date | None] = mapped_column(Date)
    # {"0": ["08:00", "20:00"], …}: opening hours by weekday (0 = Monday); any day may be set, Sunday included.
    weekly_hours: Mapped[dict] = mapped_column(JSON, default=dict)
    closure_dates: Mapped[list] = mapped_column(JSON, default=list)  # ["2026-12-25", …]
    daily_capacity: Mapped[int | None] = mapped_column(Integer)
    members_only: Mapped[bool] = mapped_column(Boolean, default=True)


class AtelierChange(Base):
    """Every change to an atelier location: who, when, what."""
    __tablename__ = "atelier_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    atelier_id: Mapped[int] = mapped_column(ForeignKey("atelier_locations.id", ondelete="CASCADE"), index=True)
    by: Mapped[str] = mapped_column(String(120), default="")
    what: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ServicePostcode(Base):
    """A postcode LAVE collects from and delivers to (services/area.py)."""
    __tablename__ = "service_postcodes"
    postcode: Mapped[str] = mapped_column(String(10), primary_key=True)  # normalised: "SW11 6AB"
    district: Mapped[str] = mapped_column(String(6), default="", index=True)
    sector: Mapped[str] = mapped_column(String(8), default="")
    source: Mapped[str] = mapped_column(String(30), default="launch")
    added_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ServiceSector(Base):
    """A whole postcode sector added to the service area by admin, e.g. "SW4 9"."""
    __tablename__ = "service_sectors"
    sector: Mapped[str] = mapped_column(String(8), primary_key=True)
    added_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AreaWaitlistEntry(Base):
    """People outside the service area who asked to hear when LAVE reaches them."""
    __tablename__ = "area_waitlist"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), default="")
    email: Mapped[str] = mapped_column(String(255))
    phone: Mapped[str] = mapped_column(String(40), default="")
    postcode: Mapped[str] = mapped_column(String(10), default="")
    district: Mapped[str] = mapped_column(String(6), default="", index=True)
    services: Mapped[list] = mapped_column(JSON, default=list)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class OrderPayment(Base):
    """Money taken for an order (or refunded, as a negative amount): at booking, after review, refunds to card."""
    __tablename__ = "order_payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(12))  # booking | adjustment | refund
    amount_pence: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | succeeded | failed
    stripe_id: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class DeletedOrder(Base):
    """What's left of an order deleted as a mistake: what it was, who removed it, when and why. No names or emails,
    so it can stay even if the client later asks to be erased."""
    __tablename__ = "deleted_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(String(12), index=True)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    summary: Mapped[str] = mapped_column(Text, default="")
    total_pence: Mapped[int] = mapped_column(Integer, default=0)
    order_created_at: Mapped[datetime | None] = mapped_column(DateTime)
    reason: Mapped[str] = mapped_column(String(300), default="")
    deleted_by: Mapped[str] = mapped_column(String(120), default="")
    deleted_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Invoice(Base):
    """An invoice for an order, usually for a business client: who it's billed to, a fixed copy of the lines and
    totals at the time it was issued, and when it's due. Never deleted; a wrong one is voided and a new one issued."""
    __tablename__ = "invoices"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True)  # INV-0001
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"), index=True)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    order_ref: Mapped[str] = mapped_column(String(12), default="")
    company: Mapped[str] = mapped_column(String(160))
    contact_name: Mapped[str] = mapped_column(String(160), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    email: Mapped[str] = mapped_column(String(255), default="")
    po_ref: Mapped[str] = mapped_column(String(80), default="")  # the client's purchase order or reference
    issued_on: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date] = mapped_column(Date)
    terms_days: Mapped[int] = mapped_column(Integer, default=14)
    # [{"what": str, "detail": str, "amount_pence": int}], then totals: what's already paid and what's due.
    lines: Mapped[list] = mapped_column(JSON, default=list)
    total_pence: Mapped[int] = mapped_column(Integer, default=0)
    paid_pence: Mapped[int] = mapped_column(Integer, default=0)
    due_pence: Mapped[int] = mapped_column(Integer, default=0)
    estimate: Mapped[bool] = mapped_column(Boolean, default=False)  # issued before the atelier counted the items
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime)
    void_reason: Mapped[str] = mapped_column(String(300), default="")


class ClientCredit(Base):
    """A client's LAVE account credit: + credit given (e.g. an order came to less), − credit used or refunded."""
    __tablename__ = "client_credits"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"))
    amount_pence: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(300), default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ClientOccasion(Base):
    """Something a member is preparing for (a wedding, a gala, a move), so LAVE can have their pieces ready."""
    __tablename__ = "client_occasions"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    title: Mapped[str] = mapped_column(String(160))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ClientGesture(Base):
    """A birthday gesture for a member: suggested by LAVE OS, then approved, changed or skipped by the founder."""
    __tablename__ = "client_gestures"
    __table_args__ = (UniqueConstraint("client_id", "occasion", "year"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    occasion: Mapped[str] = mapped_column(String(20), default="birthday")
    year: Mapped[int] = mapped_column(Integer)
    on_day: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(12), default="credit")  # credit | gift | experience | note
    title: Mapped[str] = mapped_column(String(200), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    value_pence: Mapped[int] = mapped_column(Integer, default=0)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    alternatives: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(12), default="suggested")  # suggested | approved | skipped
    decided_by: Mapped[str] = mapped_column(String(120), default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime)  # founder told it's coming up
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)  # member's birthday email
    client: Mapped[Client] = relationship()


class ResalePiece(Timestamped, Base):
    """A piece LAVE has cared for and is rehoming (Atelier → Rehome → Resell): luxury and rare, new or nearly new."""
    __tablename__ = "resale_pieces"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(160), unique=True)
    title: Mapped[str] = mapped_column(String(160))             # e.g. "Quilted Shoulder Bag"
    designer: Mapped[str] = mapped_column(String(80), default="")
    detail: Mapped[str] = mapped_column(String(160), default="")  # e.g. "Black lambskin, gold hardware"
    category: Mapped[str] = mapped_column(String(30), default="bags")      # services/resell.py CATEGORIES
    condition: Mapped[str] = mapped_column(String(20), default="nearly_new")  # new | nearly_new | vintage | rare
    price_pence: Mapped[int] = mapped_column(Integer, default=0)
    images: Mapped[list] = mapped_column(JSON, default=list)      # library photos, first one leads
    description: Mapped[str] = mapped_column(Text, default="")
    condition_notes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), default="available")  # available | reserved | sold
    show_online: Mapped[bool] = mapped_column(Boolean, default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class PartnerRole(str, enum.Enum):
    primary = "primary"
    secondary = "secondary"
    specialist = "specialist"


class PartnerStatus(str, enum.Enum):
    prospect = "prospect"
    onboarding = "onboarding"
    testing = "testing"
    approved = "approved"
    paused = "paused"
    ended = "ended"


class Partner(Timestamped, Base):
    """An outsourcing processor (SoFresh, Orange Dry Cleaning, …): who they are, what they take, the commercial terms
    and how far onboarding has got (services/partners.py). Partners never see client details: only LAVE tags."""
    __tablename__ = "partners"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    legal_entity: Mapped[str] = mapped_column(String(200), default="")
    company_number: Mapped[str] = mapped_column(String(20), default="")
    address: Mapped[str] = mapped_column(String(300), default="")
    other_sites: Mapped[str] = mapped_column(Text, default="")  # other locations or subcontractors they use
    role: Mapped[PartnerRole] = mapped_column(Enum(PartnerRole), default=PartnerRole.secondary)
    status: Mapped[PartnerStatus] = mapped_column(Enum(PartnerStatus), default=PartnerStatus.prospect)
    contacts: Mapped[list] = mapped_column(JSON, default=list)  # [{"name", "role", "phone", "email"}]
    accepts: Mapped[list] = mapped_column(JSON, default=list)  # categories they take, e.g. ["Dry cleaning", "Shirts"]
    refuses: Mapped[str] = mapped_column(Text, default="")  # refused or assess-first items
    cutoff: Mapped[str] = mapped_column(String(120), default="")  # hand-off cut-off, e.g. "10:00 weekdays"
    turnaround_days: Mapped[int | None] = mapped_column(Integer)
    express_days: Mapped[int | None] = mapped_column(Integer)
    service_notes: Mapped[str] = mapped_column(Text, default="")  # weekends, bank holidays, blackout dates
    capacity_week: Mapped[int | None] = mapped_column(Integer)  # items a normal week
    capacity_peak: Mapped[int | None] = mapped_column(Integer)
    # Commercial terms (admins only). Hybrid pricing: a rate card entry beats the percentage (services/partners.py).
    percent_bp: Mapped[int | None] = mapped_column(Integer)  # share of Net Eligible Service Revenue, basis points (2750 = 27.5%)
    vat_registered: Mapped[bool] = mapped_column(Boolean, default=False)
    invoice_cycle: Mapped[str] = mapped_column(String(10), default="monthly")  # weekly | monthly
    payment_terms_days: Mapped[int | None] = mapped_column(Integer)
    express_surcharge: Mapped[str] = mapped_column(String(60), default="")
    rework_terms: Mapped[str] = mapped_column(Text, default="")
    commercial_notes: Mapped[str] = mapped_column(Text, default="")  # minimum volume, rate-change notice, …
    liability_cap_pence: Mapped[int | None] = mapped_column(Integer)
    insurance: Mapped[str] = mapped_column(Text, default="")  # provider, cover, exclusions
    insurance_expires: Mapped[date | None] = mapped_column(Date)
    agreement_expires: Mapped[date | None] = mapped_column(Date)
    checklist: Mapped[dict] = mapped_column(JSON, default=dict)  # {"rates": "2026-12-11", …}: onboarding steps done
    notes: Mapped[str] = mapped_column(Text, default="")

    rates: Mapped[list["PartnerRate"]] = relationship(cascade="all, delete-orphan", order_by="PartnerRate.id")
    documents: Mapped[list["PartnerDocument"]] = relationship(cascade="all, delete-orphan", order_by="PartnerDocument.id")
    log: Mapped[list["PartnerLog"]] = relationship(cascade="all, delete-orphan", order_by="PartnerLog.id.desc()")


class PartnerRate(Base):
    """A fixed rate on a partner's rate card, for one service or a whole category. Beats the partner's percentage."""
    __tablename__ = "partner_rates"
    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id", ondelete="CASCADE"), index=True)
    service_id: Mapped[int | None] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"))
    category: Mapped[str] = mapped_column(String(80), default="")  # a product category, used when service_id is empty
    price_pence: Mapped[int] = mapped_column(Integer)
    service: Mapped[Service | None] = relationship()


class PartnerDocument(Base):
    """A partner's agreement, insurance certificate, price list or test result: a link (e.g. to Drive) and its expiry."""
    __tablename__ = "partner_documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(600), default="")
    expires_on: Mapped[date | None] = mapped_column(Date)
    added_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class PartnerLog(Base):
    """A dated note on a partner: a call, a decision, a change of terms or status."""
    __tablename__ = "partner_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id", ondelete="CASCADE"), index=True)
    by: Mapped[str] = mapped_column(String(120), default="")
    text: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class PartnerBatch(Timestamped, Base):
    """One hand-off of tagged items to a partner, made whenever it's needed (services/partner_batches.py). A LAVE
    driver takes it and brings it back; the manifest carries LAVE tags only, never client details.
    status: draft (being packed) → sent → back (everything returned or resolved); a draft can be cancelled."""
    __tablename__ = "partner_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(String(12), unique=True, default=lambda: new_ref("PB"))
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="draft", index=True)
    express: Mapped[bool] = mapped_column(Boolean, default=False)
    due_on: Mapped[date | None] = mapped_column(Date)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    sent_by: Mapped[str] = mapped_column(String(120), default="")
    # Sealed, numbered bags: [{"code": "PB-7K2M9P-B1", "seal": "123456"}]; each item says which bag it is in.
    bags: Mapped[list] = mapped_column(JSON, default=list)
    confirmed_count: Mapped[int | None] = mapped_column(Integer)  # what the partner counted on receipt
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime)
    back_at: Mapped[datetime | None] = mapped_column(DateTime)
    notes: Mapped[str] = mapped_column(Text, default="")  # for the partner: printed on the manifest

    partner: Mapped[Partner] = relationship()
    items: Mapped[list["PartnerItem"]] = relationship(back_populates="batch", cascade="all, delete-orphan",
                                                      order_by="PartnerItem.id")


class PartnerItem(Base):
    """One garment's trip to a partner: its cost to LAVE, fixed when the batch is sent, and what happened to it.
    status: packed → at_partner → back → passed | rework | incident; or rejected (the partner wouldn't take it)."""
    __tablename__ = "partner_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("partner_batches.id", ondelete="CASCADE"), index=True)
    garment_id: Mapped[int] = mapped_column(ForeignKey("garments.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="packed", index=True)
    bag: Mapped[str] = mapped_column(String(20), default="")
    instructions: Mapped[str] = mapped_column(Text, default="")  # for the partner, e.g. stains: printed on the manifest
    rework: Mapped[bool] = mapped_column(Boolean, default=False)  # a second go after a failed quality check
    charged: Mapped[bool] = mapped_column(Boolean, default=True)  # rework the partner does free is not charged
    partner_fault: Mapped[bool] = mapped_column(Boolean, default=False)  # a failed quality check that was theirs
    quote_pence: Mapped[int | None] = mapped_column(Integer)  # an agreed quote for specialist work
    revenue_pence: Mapped[int | None] = mapped_column(Integer)  # Net Eligible Service Revenue when sent
    cost_pence: Mapped[int | None] = mapped_column(Integer)  # fixed when sent
    cost_basis: Mapped[str] = mapped_column(String(120), default="")  # how the cost was worked out
    note: Mapped[str] = mapped_column(Text, default="")  # why rejected, what failed quality check
    back_at: Mapped[datetime | None] = mapped_column(DateTime)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    statement_id: Mapped[int | None] = mapped_column(ForeignKey("partner_statements.id", ondelete="SET NULL"), index=True)

    batch: Mapped[PartnerBatch] = relationship(back_populates="items")
    garment: Mapped[Garment] = relationship()


class PartnerIncident(Timestamped, Base):
    """Damage, loss or a treatment failure at a partner. A credit comes off the partner's statement only once it is
    agreed with them (status agreed)."""
    __tablename__ = "partner_incidents"
    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("partner_items.id", ondelete="SET NULL"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # damage | loss | treatment | other
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), default="open")  # open | agreed | declined | closed
    credit_pence: Mapped[int | None] = mapped_column(Integer)  # claimed, then agreed
    agreed_at: Mapped[datetime | None] = mapped_column(DateTime)
    by: Mapped[str] = mapped_column(String(120), default="")
    log: Mapped[list] = mapped_column(JSON, default=list)  # [{"at", "by", "text"}]
    statement_id: Mapped[int | None] = mapped_column(ForeignKey("partner_statements.id", ondelete="SET NULL"), index=True)

    partner: Mapped[Partner] = relationship()
    item: Mapped[PartnerItem | None] = relationship()


class PartnerStatement(Timestamped, Base):
    """What LAVE owes a partner for one invoice period (weekly or monthly, per the partner's terms): every item the
    partner returned in the period at its fixed cost, less credits agreed for incidents, plus any adjustments; VAT if
    the partner is registered (services/partner_statements.py). Checked against the partner's invoice, then paid and
    locked. status: open → paid."""
    __tablename__ = "partner_statements"
    __table_args__ = (UniqueConstraint("partner_id", "period_start"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(String(12), unique=True, default=lambda: new_ref("PS"))
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)  # inclusive
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)
    adjustments: Mapped[list] = mapped_column(JSON, default=list)  # [{"label", "pence", "by", "at"}]: express, extras…
    vat_rate_bp: Mapped[int] = mapped_column(Integer, default=0)  # 2000 when the partner is VAT registered
    net_pence: Mapped[int] = mapped_column(Integer, default=0)
    vat_pence: Mapped[int] = mapped_column(Integer, default=0)
    gross_pence: Mapped[int] = mapped_column(Integer, default=0)
    due_on: Mapped[date | None] = mapped_column(Date)
    invoice_ref: Mapped[str] = mapped_column(String(80), default="")
    invoice_total_pence: Mapped[int | None] = mapped_column(Integer)  # the partner's invoice, gross
    invoice_lines: Mapped[list] = mapped_column(JSON, default=list)  # [{"tag", "pence"}] pasted from their invoice
    paid_on: Mapped[date | None] = mapped_column(Date)
    paid_ref: Mapped[str] = mapped_column(String(120), default="")
    paid_by: Mapped[str] = mapped_column(String(120), default="")
    notes: Mapped[str] = mapped_column(Text, default="")

    partner: Mapped[Partner] = relationship()
    items: Mapped[list["PartnerItem"]] = relationship(order_by="PartnerItem.back_at", foreign_keys="PartnerItem.statement_id")
    credits: Mapped[list["PartnerIncident"]] = relationship(order_by="PartnerIncident.id", foreign_keys="PartnerIncident.statement_id")


class PlanVersion(Base):
    """A saved version of the business plan (Admin → Plan vs actual): the model's drivers and the green/amber/red
    bands. Exactly one is live; every comparison, and Profitability's cost figures, use it. Saving makes a new version."""
    __tablename__ = "plan_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[int] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    drivers: Mapped[dict] = mapped_column(JSON, default=dict)
    bands: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(Text, default="")
    live: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_by: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class PlanWatch(Base):
    """A threshold on one number (services/plan.py METRICS). Checked daily; an email when it is crossed and when it
    recovers, never every day in between."""
    __tablename__ = "plan_watches"
    id: Mapped[int] = mapped_column(primary_key=True)
    metric: Mapped[str] = mapped_column(String(40))
    op: Mapped[str] = mapped_column(String(2))          # "<" or ">"
    threshold: Mapped[float] = mapped_column(Float)
    window: Mapped[str] = mapped_column(String(12))     # "2w", "4w" or "month"
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    crossed: Mapped[bool] = mapped_column(Boolean, default=False)
    last_value: Mapped[float | None] = mapped_column(Float)
    checked_on: Mapped[date | None] = mapped_column(Date)
    changed_at: Mapped[datetime | None] = mapped_column(DateTime)
    readings: Mapped[list] = mapped_column(JSON, default=list)   # last few [date, value]


class ConciergeChat(Base):
    """One conversation with the website concierge (services/concierge). Kept so staff can read how it's doing, and
    so a thumbs-down with a note becomes a lesson in the playbook. Deleted after CHAT_KEEP_DAYS."""
    __tablename__ = "concierge_chats"
    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(40), unique=True, index=True)  # the browser's handle on its chat
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    transcript: Mapped[list] = mapped_column(JSON, default=list)   # [{"role", "text", "tools": [...], "at"}]
    turns: Mapped[int] = mapped_column(Integer, default=0)
    rating: Mapped[int] = mapped_column(Integer, default=0)        # 1 helpful, -1 not, 0 not rated
    feedback: Mapped[str] = mapped_column(Text, default="")
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now(), index=True)
