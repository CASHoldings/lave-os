"""The wording of the customer-journey emails, editable in Admin → Journey → Emails.

Each email is a list of fields in the order they appear: the subject, paragraphs and button labels. The defaults
live here; an edit is saved as a setting ("email:<key>") holding only the fields that differ. Where the button goes,
the greeting, the signature and the footer stay fixed, so an edit can't break a link or the LAVE look.

Paragraphs can use fill-ins such as {plan}; each email lists the ones it understands, and saving rejects others.
"""
import json
import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.services import letters, shop

SUBJECT, TEXT, BUTTON = "subject", "text", "button"
FILL_IN = re.compile(r"{(\w*)}")


@dataclass
class Field:
    key: str
    label: str
    kind: str
    default: str
    optional_when: str = ""  # a note shown in admin when the field is only used sometimes


@dataclass
class Email:
    key: str
    name: str
    when: str
    fields: list[Field]
    fill_ins: dict[str, str]  # name → sample value used in the preview
    closing: str = letters.AGAIN
    note: str = ""
    extra: list[str] = field(default_factory=list)  # fixed lines added in code, shown in admin as a note


EMAILS: dict[str, Email] = {e.key: e for e in [
    Email("welcome", "Welcome to membership", "When someone becomes a member", [
        Field("subject", "Subject", SUBJECT, "Welcome to LAVE {plan}"),
        Field("intro", "Opening", TEXT, "How lovely to welcome you as a LAVE {plan} member."),
        Field("founding", "Founding line", TEXT, "You're founding member no. {founding_number}. Your founding price "
              "stays the same for as long as you remain a member.", "Only for founding members"),
        Field("care", "Care preferences", TEXT, "Tell us how you like your shirts, starch and fragrance once, and "
              "we'll care for every piece that way."),
        Field("care_button", "Care preferences button", BUTTON, "Set your care preferences"),
        Field("about", "About you (sent after their first order)", TEXT, "To make your membership yours, tell us a little about you: your birthday, "
              "how you like us to be in touch, the pieces that matter most and anything you're preparing for. Every "
              "answer is optional, and you can change or delete them at any time."),
        Field("about_button", "About you button", BUTTON, "Tell us about you"),
    ], {"plan": "Essence", "founding_number": "12"}, closing=letters.SOON),
    Email("feedback", "How did we do?", "24 hours after an order is delivered", [
        Field("subject", "Subject", SUBJECT, "How did we do?"),
        Field("intro", "Opening", TEXT, "Your pieces from order {order_ref} came home yesterday. How did we do? "
              "Pick a score out of 5; one click is all it takes."),
        Field("after", "After the scores", TEXT, "If anything wasn't right, tell us and we'll put it right."),
    ], {"order_ref": "LV-7Q2K"}, note="The five score buttons sit between the two paragraphs."),
    Email("allowance", "Allowance reminder", "From the 20th, to members who haven't booked that month", [
        Field("subject", "Subject", SUBJECT, "Your LAVE collection this month"),
        Field("intro", "Message", TEXT, "You haven't booked a collection yet this {month}, and your {plan} allowance "
              "is waiting. It doesn't carry over to next month."),
        Field("button", "Button", BUTTON, "Book a collection"),
    ], {"month": "December", "plan": "Essence"}, extra=["An unsubscribe line"]),
    Email("upgrade", "Elevate suggestion", "Essence members booking twice a month or more, at most every 6 months", [
        Field("subject", "Subject", SUBJECT, "A LAVE plan that fits how you use us"),
        Field("intro", "Message", TEXT, "You've booked with us at least twice a month lately. Elevate includes weekly "
              "collection with one-hour windows, 2 bags, a repair and a storage box each month, so it may suit you "
              "better than Essence."),
        Field("button", "Button", BUTTON, "Compare plans"),
    ], {}, extra=["An unsubscribe line"]),
    Email("winback", "Win-back", "30 and 90 days after a membership ends", [
        Field("subject", "Subject", SUBJECT, "We've missed caring for your wardrobe"),
        Field("intro", "Message", TEXT, "It's been a little while since your LAVE membership ended, and we'd love to "
              "look after your pieces again. Your Wardrobe and care preferences are still here, so picking up takes "
              "a minute."),
        Field("button", "Button", BUTTON, "Come back to LAVE"),
    ], {}, extra=["The next member evening, if one is listed", "An unsubscribe line"]),
    Email("quiet", "Quiet client", "60 days after a pay-as-you-go client's last order", [
        Field("subject", "Subject", SUBJECT, "Your LAVE Wardrobe is waiting"),
        Field("intro", "Message", TEXT, "It's been two months since your last LAVE collection. Everything we've cared "
              "for is in your Wardrobe, so you can book the same pieces again in a couple of taps."),
        Field("button", "Button", BUTTON, "Book these again"),
    ], {}, extra=["The next member evening, if one is listed", "An unsubscribe line"]),
    Email("referral_friend", "Invited friend's welcome", "When an invited friend confirms their email", [
        Field("subject", "Subject", SUBJECT, "{inviter} invited you to LAVE"),
        Field("intro", "Message", TEXT, "{inviter} thought you'd like LAVE, so there's {credit} of credit on your "
              "account towards your first collection."),
        Field("button", "Button", BUTTON, "Book your first collection"),
    ], {"inviter": "Leo", "credit": "£10.00"}, closing=letters.SOON),
    Email("referral_thanks", "Referral thank-you", "After an invited friend's first paid order", [
        Field("subject", "Subject", SUBJECT, "Thank you for introducing a friend to LAVE"),
        Field("intro", "Message", TEXT, "{friend} has had their first LAVE collection. As a thank you, there's "
              "{credit} of credit on your account, towards an extra bag or a repair."),
        Field("button", "Button", BUTTON, "Invite someone else"),
    ], {"friend": "Amara", "credit": "£15.00"}),
]}

LIMITS = {SUBJECT: 150, BUTTON: 40, TEXT: 1500}


class CopyError(ValueError):
    pass


def _saved(db: Session, key: str) -> dict:
    raw = shop.setting(db, f"email:{key}", "")
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def wording(db: Session, key: str, edits: dict | None = None) -> dict[str, str]:
    """Every field's current text: the default, or the saved edit, or (for a preview) the unsaved edit."""
    email = EMAILS[key]
    saved = _saved(db, key) if edits is None else {}
    chosen = edits if edits is not None else saved
    out = {}
    for f in email.fields:
        value = (chosen.get(f.key) or "").strip()
        out[f.key] = value or f.default
    return out


def check(key: str, edits: dict) -> dict[str, str]:
    """Clean an edit, or raise CopyError naming the field that's wrong."""
    email = EMAILS[key]
    clean = {}
    for f in email.fields:
        value = str(edits.get(f.key) or "").strip()
        if not value or value == f.default:
            continue
        if f.kind != TEXT:
            value = " ".join(value.split())
        if len(value) > LIMITS[f.kind]:
            raise CopyError(f"{f.label} is too long (at most {LIMITS[f.kind]} characters).")
        unknown = sorted({n for n in FILL_IN.findall(value) if n not in email.fill_ins})
        if unknown:
            allowed = ", ".join("{" + n + "}" for n in email.fill_ins) or "none"
            raise CopyError(f"{f.label} uses {{{unknown[0]}}}, which this email can't fill in. Fill-ins it knows: {allowed}.")
        clean[f.key] = value
    return clean


def save(db: Session, key: str, edits: dict) -> dict:
    clean = check(key, edits)
    shop.set_setting(db, f"email:{key}", json.dumps(clean) if clean else "")
    db.commit()
    return describe(db, key)


def reset(db: Session, key: str) -> dict:
    shop.set_setting(db, f"email:{key}", "")
    db.commit()
    return describe(db, key)


class _Fill(dict):
    def __missing__(self, name):  # a fill-in this send doesn't have stays visible rather than failing
        return "{" + name + "}"


def fill(text: str, values: dict) -> str:
    return FILL_IN.sub(lambda m: str(_Fill(values)[m.group(1)]) if m.group(1) else m.group(0), text)


def build(db: Session, key: str, values: dict, urls: dict[str, str], skip: set[str] = frozenset(),
          extra: dict[str, list] | None = None, edits: dict | None = None) -> tuple[str, list]:
    """The subject and letter blocks for one send. Buttons take their address from urls (by field key); extra adds
    blocks in code after the named field (e.g. the score buttons, the next event)."""
    words = wording(db, key, edits)
    subject, blocks = "", []
    for f in EMAILS[key].fields:
        if f.key in skip:
            continue
        text = fill(words[f.key], values)
        if f.kind == SUBJECT:
            subject = text
        elif f.kind == BUTTON:
            blocks.append(letters.Button(text, urls[f.key]))
        else:
            blocks.append(text)
        blocks.extend((extra or {}).get(f.key, []))
    return subject, blocks


def send(db: Session, key: str, to: str, first_name: str | None, values: dict, urls: dict[str, str], **kw) -> bool:
    subject, blocks = build(db, key, values, urls, **kw)
    return letters.send(to, subject, first_name, blocks, EMAILS[key].closing)


def describe(db: Session, key: str) -> dict:
    email, saved = EMAILS[key], _saved(db, key)
    return {"key": key, "name": email.name, "when": email.when, "note": email.note, "extra": email.extra,
            "edited": bool(saved), "fill_ins": list(email.fill_ins),
            "fields": [{"key": f.key, "label": f.label, "kind": f.kind, "default": f.default,
                        "value": saved.get(f.key) or f.default, "only": f.optional_when} for f in email.fields]}


def catalogue(db: Session) -> list[dict]:
    return [describe(db, k) for k in EMAILS]


def sample(db: Session, key: str, edits: dict | None = None) -> tuple[str, str, str]:
    """A preview with sample values: (subject, plain text, html)."""
    from app.config import get_settings
    site = get_settings().site_url.rstrip("/")
    email = EMAILS[key]
    urls = {f.key: f"{site}/" for f in email.fields if f.kind == BUTTON}
    extra: dict[str, list] = {}
    if key == "feedback":
        extra["intro"] = [letters.Rating([(str(n), f"{site}/feedback/") for n in range(5, 0, -1)])]
    last = email.fields[-1].key
    if "The next member evening, if one is listed" in email.extra:
        extra.setdefault(email.fields[-2].key, []).extend(
            ["Our next member evening is Winter Wardrobe Evening, Thursday 21 January 2027, 6.30pm to 8.30pm.",
             letters.Button("See the event", f"{site}/")])
    if "An unsubscribe line" in email.extra:
        extra.setdefault(last, []).append(f"Prefer not to get notes like this? Stop them here: {site}/emails/off/…/")
    subject, blocks = build(db, key, email.fill_ins, urls, extra=extra, edits=edits)
    text, html = letters.compose(subject, letters.hello("Leo"), blocks, email.closing)
    return subject, text, html
