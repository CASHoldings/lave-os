"""What the client tells us about a piece they want quoted: a short description and up to three photos.

Added from Your list, on the "Something else? We'll quote it" line (Stanley, 15 Dec 2026). Before booking, it's kept in
the visitor's lave_quote cookie (the list itself is a cookie too); the photos go straight into private photo storage
(garments/, never served by /media/). At booking it's copied onto the quote line of the order's requested_items as
"note" and "photos", so staff see it in Admin when they price the piece.
"""
import base64
import json
import re
import secrets

from fastapi import HTTPException

from app.services import media, storage
from app.services.clock import local_now

COOKIE = "lave_quote"
MAX_TEXT = 600
MAX_PHOTOS = 3
MAX_PHOTO = 20 * 1024 * 1024
PHOTO_WIDTH = 1600
PHOTO_NAME = re.compile(rf"{storage.PRIVATE}quote-\d{{6}}-[0-9a-f]{{16}}\.(jpg|png|webp)$")


def empty() -> dict:
    return {"text": "", "photos": []}


def load(raw: str | None) -> dict:
    """The visitor's note from their cookie; anything unexpected is dropped."""
    if not raw:
        return empty()
    try:
        data = json.loads(base64.urlsafe_b64decode(raw.encode() + b"=" * (-len(raw) % 4)))
    except (ValueError, TypeError):
        return empty()
    if not isinstance(data, dict):
        return empty()
    text = data.get("text") if isinstance(data.get("text"), str) else ""
    photos = [p for p in data.get("photos") or [] if isinstance(p, str) and PHOTO_NAME.match(p)]
    return {"text": clean(text), "photos": list(dict.fromkeys(photos))[:MAX_PHOTOS]}


def dump(note: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(note, separators=(",", ":")).encode()).decode().rstrip("=")


def clean(text: str) -> str:
    return text.replace("\r", "").strip()[:MAX_TEXT]


def has(note: dict) -> bool:
    return bool(note["text"] or note["photos"])


def save_photo(data: bytes) -> str:
    """Keep a photo the visitor sent in private storage; returns its name."""
    if not data:
        raise HTTPException(400, "Choose a photo to add.")
    if len(data) > MAX_PHOTO:
        raise HTTPException(413, "That photo is too large (20 MB at most).")
    ext = media.sniff(data)
    if ext not in (".jpg", ".png", ".webp"):
        raise HTTPException(400, "Use a JPEG, PNG or WebP photo. (On an iPhone, the camera sends JPEG.)")
    data = media.slim(data, ext, PHOTO_WIDTH)
    name = f"{storage.PRIVATE}quote-{local_now():%Y%m}-{secrets.token_hex(8)}{ext}"
    storage.current().write(name, data)
    return name


def photo_path(name: str):
    path = storage.current().path(name) if PHOTO_NAME.match(name or "") else None
    if not path:
        raise HTTPException(404, "Photo not found.")
    return path


def attach(lines: list[dict], note: dict) -> list[dict]:
    """Put the note on the booked quote line (if there is one)."""
    from app.services.repository import QUOTE_IT
    if has(note):
        for line in lines:
            if line.get("kind") == "item" and line.get("name") == QUOTE_IT:
                line["note"], line["photos"] = note["text"], list(note["photos"])
                break
    return lines


def order_photo(order, index: int) -> str:
    """The name of the index-th quote photo on an order (for staff)."""
    names = [p for line in order.requested_items or [] for p in line.get("photos") or []]
    if not 0 <= index < len(names):
        raise HTTPException(404, "Photo not found.")
    return names[index]
