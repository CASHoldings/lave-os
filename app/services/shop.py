"""The Apothecary shop: products, the basket, checkout through Stripe, and the selling switch."""
import json
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException
import time
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    Client,
    MembershipStatus,
    Product,
    ProductVariant,
    ShopOrder,
    ShopOrderLine,
    ShopOrderStatus,
    SiteSetting,
    WaitlistEntry,
)
from app.services import letters
from app.services.clock import local_now

SAMPLE = Path(__file__).resolve().parent.parent / "site" / "data" / "apothecary_products.json"
WP = "https://lavelondon.com/wp-content/uploads/"
MAX_QTY = 10
# Stock is held for a buyer while they're on Stripe's payment page. Stripe closes that page after PAY_MINUTES
# (its shortest allowed), so a payment can't arrive after the hold ends.
PAY_MINUTES = 31
HOLD_MINUTES = 35


# Settings

def setting(db: Session, key: str, default: str = "") -> str:
    row = db.get(SiteSetting, key)
    return row.value if row else default


def set_setting(db: Session, key: str, value: str) -> None:
    row = db.get(SiteSetting, key) or SiteSetting(key=key)
    row.value = value
    db.add(row)


def selling(db: Session) -> bool:
    return setting(db, "shop_selling") == "on"


def set_selling(db: Session, on: bool) -> int:
    """Turn selling on or off. The first time it goes on, email everyone on the waitlist. Returns emails sent."""
    set_setting(db, "shop_selling", "on" if on else "off")
    sent = 0
    if on:
        url = get_settings().site_url + "/apothecary/"
        for entry in db.scalars(select(WaitlistEntry).where(WaitlistEntry.notified_at.is_(None))):
            letters.send(entry.email, "The LAVE Apothecary is open", entry.first_name, [
                "Thank you for waiting. The LAVE Apothecary is now open.",
                "Our detergents, treatments and tools come straight from the atelier, made to care for your textiles "
                "at home the way we care for them here.",
                letters.Button("Visit the Apothecary", url),
            ], letters.SOON)
            entry.notified_at = local_now()
            sent += 1
    db.commit()
    return sent


# Catalogue

def load_sample_products(db: Session, stock: int = 24) -> int:
    if db.scalar(select(Product).limit(1)):
        return 0
    data = json.loads(SAMPLE.read_text())
    scents = data["scents"]
    for i, p in enumerate(data["products"]):
        prod = Product(slug=p["slug"], name=p["name"], summary=p["summary"], image=p["image"],
                       menu_sub=p["menu"][0], menu_item=p["menu"][1], sort=i)
        for size in p["options"]["size"]:
            for scent_key in p["options"]["scent"] or [""]:
                scent = scents.get(scent_key, "")
                sku = "-".join(x for x in [p["slug"], size, scent_key] if x).upper().replace(" ", "")[:60]
                prod.variants.append(ProductVariant(sku=sku, size=size, scent=scent, price_pence=p["prices"][size], stock=stock))
        db.add(prod)
    db.commit()
    return len(data["products"])


def image_url(product: Product) -> str:
    return product.image if product.image.startswith(("http", "/")) or not product.image else WP + product.image


def products(db: Session, menu_sub: str | None = None, menu_item: str | None = None) -> list[Product]:
    q = select(Product).where(Product.active.is_(True))
    if menu_sub:
        q = q.where(Product.menu_sub == menu_sub)
    if menu_item:
        q = q.where(Product.menu_item == menu_item)
    return list(db.scalars(q.order_by(Product.sort, Product.name)))


def product_by_slug(db: Session, slug: str) -> Product | None:
    return db.scalar(select(Product).where(Product.slug == slug, Product.active.is_(True)))


def options(product: Product) -> dict:
    live = [v for v in product.variants if v.active]
    sizes = list(dict.fromkeys(v.size for v in live))
    scents = list(dict.fromkeys(v.scent for v in live if v.scent))
    return {
        "sizes": sizes, "scents": scents,
        "from_pence": min((v.price_pence for v in live), default=0),
        "variants": [{"id": v.id, "size": v.size, "scent": v.scent, "price_pence": v.price_pence, "in_stock": v.stock > 0}
                     for v in live],
    }


def find_variant(product: Product, size: str, scent: str) -> ProductVariant | None:
    return next((v for v in product.variants if v.active and v.size == size and (v.scent or "") == (scent or "")), None)


# Basket (kept in a cookie as {variant_id: qty}; prices always come from the database)

def parse_basket(raw: str | None) -> dict[int, int]:
    try:
        data = json.loads(raw or "{}")
        return {int(k): max(1, min(MAX_QTY, int(v))) for k, v in data.items() if int(v) > 0}
    except (ValueError, TypeError, AttributeError):
        return {}


def dump_basket(basket: dict[int, int]) -> str:
    return json.dumps({str(k): v for k, v in basket.items()}, separators=(",", ":"))


@dataclass
class Line:
    variant: ProductVariant
    qty: int

    @property
    def total(self) -> int:
        return self.variant.price_pence * self.qty


@dataclass
class Totals:
    lines: list[Line]
    subtotal: int
    shipping: int
    total: int
    shipping_note: str

    @property
    def count(self) -> int:
        return sum(l.qty for l in self.lines)


def is_member(client: Client | None) -> bool:
    return bool(client and client.membership and client.membership.is_active)


def totals(db: Session, basket: dict[int, int], client: Client | None, fulfilment: str = "delivery") -> Totals:
    lines = []
    for vid, qty in basket.items():
        v = db.get(ProductVariant, vid)
        if v and v.active and v.product.active:
            lines.append(Line(v, qty))
    subtotal = sum(l.total for l in lines)
    s = get_settings()
    if fulfilment == "collect":
        shipping, note = 0, "Collect from the atelier"
    elif is_member(client):
        shipping, note = 0, "Free delivery for members"
    elif subtotal >= s.shop_free_shipping_over_pence:
        shipping, note = 0, f"Free delivery over £{s.shop_free_shipping_over_pence / 100:.0f}"
    else:
        shipping, note = s.shop_shipping_pence, f"UK delivery. Free over £{s.shop_free_shipping_over_pence / 100:.0f}"
    if not lines:
        shipping = 0
    return Totals(lines, subtotal, shipping, subtotal + shipping, note)


# Checkout

def held(db: Session, variant_ids, exclude_order_id: int | None = None) -> dict[int, int]:
    """Quantities held by unpaid orders whose buyers may still be paying, per variant."""
    ids = list(variant_ids)
    if not ids:
        return {}
    q = (select(ShopOrderLine.variant_id, func.sum(ShopOrderLine.quantity))
         .join(ShopOrder, ShopOrder.id == ShopOrderLine.order_id)
         .where(ShopOrder.status == ShopOrderStatus.pending_payment, ShopOrder.hold_until > local_now(),
                ShopOrderLine.variant_id.in_(ids))
         .group_by(ShopOrderLine.variant_id))
    if exclude_order_id:
        q = q.where(ShopOrder.id != exclude_order_id)
    return {vid: int(n or 0) for vid, n in db.execute(q)}


def available(db: Session, variant: ProductVariant) -> int:
    """Stock not held for someone else's checkout."""
    return max(0, variant.stock - held(db, [variant.id]).get(variant.id, 0))


def create_order(db: Session, basket: dict[int, int], client: Client | None, fulfilment: str) -> ShopOrder:
    t = totals(db, basket, client, fulfilment)
    if not t.lines:
        raise HTTPException(400, "Your basket is empty.")
    holds = held(db, [l.variant.id for l in t.lines])
    short = [l for l in t.lines if l.variant.stock - holds.get(l.variant.id, 0) < l.qty]
    if short:
        names = ", ".join(f"{l.variant.product.name} ({l.variant.label})" for l in short)
        if all(l.variant.stock >= l.qty for l in short):  # there is stock, but someone is paying for it right now
            raise HTTPException(409, f"Someone is buying the last of {names} right now. Reduce the quantity, "
                                     f"or try again in {HOLD_MINUTES} minutes in case they don't complete it.")
        raise HTTPException(409, f"Not enough stock for {names}. Reduce the quantity and try again.")
    order = ShopOrder(client_id=client.id if client else None, email=client.email if client else "",
                      fulfilment=fulfilment, subtotal_pence=t.subtotal, shipping_pence=t.shipping, total_pence=t.total,
                      hold_until=local_now() + timedelta(minutes=HOLD_MINUTES))
    for l in t.lines:
        order.lines.append(ShopOrderLine(variant_id=l.variant.id, name=l.variant.product.name, variant_label=l.variant.label,
                                         unit_price_pence=l.variant.price_pence, quantity=l.qty))
    db.add(order)
    db.commit()
    return order


def release_checkout(db: Session, ref: str, key: str) -> bool:
    """The buyer came back to the basket from Stripe and is starting again: close their earlier payment page and
    free what it held, so they don't block themselves. Only with the order's secret key, and only if Stripe agrees
    the page is closed (it can't be paid after that)."""
    import secrets as _secrets
    order = by_ref(db, ref)
    if not order or order.status != ShopOrderStatus.pending_payment or not key \
            or not _secrets.compare_digest(key, order.view_key or ""):
        return False
    if order.stripe_session_id:
        from app.services.payments import _stripe
        try:
            s = _stripe().v1.checkout.sessions.retrieve(order.stripe_session_id).to_dict()
            if s.get("status") == "open":
                s = _stripe().v1.checkout.sessions.expire(order.stripe_session_id).to_dict()
        except Exception:  # can't be sure the page is closed: leave the hold to run out on its own
            return False
        if s.get("status") != "expired":
            return False
    order.status = ShopOrderStatus.cancelled
    order.hold_until = None
    db.commit()
    return True


def stripe_checkout_url(db: Session, order: ShopOrder) -> str:
    from app.services.payments import _stripe  # raises a friendly 503 when Stripe isn't configured
    s = get_settings()
    params = {
        "mode": "payment",
        "line_items": [{"quantity": l.quantity, "price_data": {
            "currency": "gbp", "unit_amount": l.unit_price_pence,
            "product_data": {"name": l.name + (f" ({l.variant_label})" if l.variant_label else "")}}} for l in order.lines],
        "success_url": f"{s.site_url}/checkout/done/{order.ref}/?key={order.view_key}&session={{CHECKOUT_SESSION_ID}}",
        "cancel_url": f"{s.site_url}/basket/",
        "metadata": {"lave_shop_order": order.ref},
        "expires_at": int(time.time()) + PAY_MINUTES * 60,  # before the stock hold ends
        "payment_intent_data": {"metadata": {"lave_shop_order": order.ref}},
    }
    if order.shipping_pence:
        params["line_items"].append({"quantity": 1, "price_data": {"currency": "gbp", "unit_amount": order.shipping_pence,
                                                                   "product_data": {"name": "UK delivery"}}})
    if order.fulfilment == "delivery":
        params["shipping_address_collection"] = {"allowed_countries": ["GB"]}
    if order.email:
        params["customer_email"] = order.email
    session = _stripe().v1.checkout.sessions.create(params=params)
    order.stripe_session_id = session.id
    db.commit()
    return session.url


def mark_paid(db: Session, order: ShopOrder, email: str = "", address: dict | None = None) -> None:
    """Record payment once (webhook and return page may both call this) and take the stock."""
    if order.status != ShopOrderStatus.pending_payment:
        return
    order.status = ShopOrderStatus.paid
    order.paid_at = local_now()
    if email and not order.email:
        order.email = email
    if address:
        order.shipping_address = address
    short = []
    for line in order.lines:
        v = db.get(ProductVariant, line.variant_id) if line.variant_id else None
        if v:
            if v.stock < line.quantity:
                short.append(f"{line.name} ({line.variant_label}): paid for {line.quantity}, {v.stock} in stock")
            v.stock = max(0, v.stock - line.quantity)
    order.stock_issue = "; ".join(short)
    db.commit()
    if order.email:
        rows = [(f"{l.quantity} × {l.name}" + (f" ({l.variant_label})" if l.variant_label else ""),
                 f"£{l.unit_price_pence * l.quantity / 100:.2f}") for l in order.lines]
        rows += [("Delivery" if order.fulfilment == "delivery" else "Collection from the atelier",
                  f"£{order.shipping_pence / 100:.2f}"), ("Total", f"£{order.total_pence / 100:.2f}")]
        how = ("We'll email you as soon as it's on its way." if order.fulfilment == "delivery" else
               "We'll let you know as soon as it's ready to collect from the atelier.")
        letters.send(order.email, f"Thank you for your LAVE Apothecary order {order.ref}", order_first_name(order), [
            "Thank you for your order. It has been received and paid for, and the atelier is preparing it now.",
            f"Order {order.ref}",
            letters.Table(rows),
            how,
            letters.Button("View your order", order_url(order)),
        ], f"{letters.CARE} Thank you for bringing our care into your home.")


def order_url(order: ShopOrder) -> str:
    return f"{get_settings().site_url}/checkout/done/{order.ref}/?key={order.view_key}"


def order_first_name(order: ShopOrder) -> str:
    """For the greeting: the client's first name, or the first word of the delivery name."""
    if order.client and order.client.first_name:
        return order.client.first_name
    return ((order.shipping_address or {}).get("name") or "").split(" ")[0]


def by_ref(db: Session, ref: str) -> ShopOrder | None:
    return db.scalar(select(ShopOrder).where(ShopOrder.ref == ref.upper()))
