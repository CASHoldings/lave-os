"""The piece to quote: the client describes it and adds photos on Your list; staff see both on the order."""
import io

from PIL import Image
from sqlalchemy import select

from app.models import Service
from app.services import quote_notes, repository
from tests.test_billing import _book


def _jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (120, 90, 60)).save(out, "JPEG")
    return out.getvalue()


def _quote_item(db_session) -> int:
    with db_session() as db:
        return db.scalar(select(Service.id).where(Service.name == repository.QUOTE_IT))


def _send(api, text="", photo: bytes | None = None, remove: int | None = None):
    data = {"text": text, **({"remove": str(remove)} if remove is not None else {})}
    files = {"photo": ("coat.jpg", photo, "image/jpeg")} if photo else None
    return api.post("/atelier/list/quote/", data=data, files=files, follow_redirects=False)


def test_list_offers_a_description_box_on_the_quote_line_only(api, db_session):
    shirt = db_session().scalar(select(Service.id).where(Service.name == "Shirt, non-member folded"))
    api.cookies.set("lave_list", f"i{shirt}:5")
    assert 'action="/atelier/list/quote/"' not in api.get("/atelier/list/").text
    api.cookies.set("lave_list", f"i{shirt}:5,i{_quote_item(db_session)}:1")
    page = api.get("/atelier/list/").text
    assert 'action="/atelier/list/quote/"' in page and "Tell us about it" in page and 'type="file"' in page


def test_description_and_photos_are_kept_until_booking(api, db_session):
    api.cookies.set("lave_list", f"i{_quote_item(db_session)}:1")
    r = _send(api, "Cream wool cape coat, fur collar", _jpeg())
    assert r.status_code == 303 and r.headers["location"] == "/atelier/list/#quote"
    note = quote_notes.load(api.cookies.get(quote_notes.COOKIE))
    assert note["text"] == "Cream wool cape coat, fur collar" and len(note["photos"]) == 1
    page = api.get("/atelier/list/").text
    assert "Cream wool cape coat" in page and "/atelier/list/quote/photo/0" in page
    shown = api.get("/atelier/list/quote/photo/0")
    assert shown.status_code == 200 and shown.headers["content-type"] == "image/jpeg"
    # Private: the public photo address never serves it.
    assert api.get("/media/" + note["photos"][0]).status_code == 404


def test_up_to_three_photos_and_remove(api, db_session):
    api.cookies.set("lave_list", f"i{_quote_item(db_session)}:1")
    for _ in range(3):
        _send(api, "Rug", _jpeg())
    r = _send(api, "Rug", _jpeg())
    assert "error=" in r.headers["location"]
    assert len(quote_notes.load(api.cookies.get(quote_notes.COOKIE))["photos"]) == 3
    _send(api, "Rug", remove=0)
    assert len(quote_notes.load(api.cookies.get(quote_notes.COOKIE))["photos"]) == 2


def test_not_a_photo_is_refused(api, db_session):
    api.cookies.set("lave_list", f"i{_quote_item(db_session)}:1")
    r = _send(api, "Kaftan", b"%PDF-1.4 not an image")
    assert "error=" in r.headers["location"] and "JPEG" in api.get(r.headers["location"]).text


def test_a_made_up_photo_name_in_the_cookie_is_ignored(api):
    forged = quote_notes.dump({"text": "x", "photos": ["garments/202611-0123456789abcdef.jpg", "../secret.jpg"]})
    assert quote_notes.load(forged)["photos"] == []
    api.cookies.set(quote_notes.COOKIE, forged)
    assert api.get("/atelier/list/quote/photo/0").status_code == 404
    assert quote_notes.load("not base64 at all!")["text"] == ""


def test_booking_carries_the_note_to_staff(api, client_headers, staff_headers, db_session):
    api.cookies.set("lave_list", f"i{_quote_item(db_session)}:1")
    _send(api, "Silk kimono, hand-painted", _jpeg())
    r = _book(api, client_headers)
    assert r.status_code == 201, r.text
    assert not api.cookies.get(quote_notes.COOKIE)
    order = api.get(f"/api/staff/orders/{r.json()['id']}", headers=staff_headers).json()
    line = next(x for x in order["requested_items"] if x["name"] == repository.QUOTE_IT)
    assert line["note"] == "Silk kimono, hand-painted" and len(line["photos"]) == 1
    photo = api.get(f"/api/staff/orders/{order['id']}/quote-photos/0", headers=staff_headers)
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg"
    assert api.get(f"/api/staff/orders/{order['id']}/quote-photos/1", headers=staff_headers).status_code == 404
    assert api.get(f"/api/staff/orders/{order['id']}/quote-photos/0").status_code in (401, 403)


def test_no_quote_line_means_no_note_on_the_order(api, client_headers, db_session):
    shirt = db_session().scalar(select(Service.id).where(Service.name == "Shirt, non-member folded"))
    api.cookies.set("lave_list", f"i{shirt}:7")
    api.cookies.set(quote_notes.COOKIE, quote_notes.dump({"text": "left over", "photos": []}))
    r = _book(api, client_headers)
    assert r.status_code == 201, r.text
    assert all("note" not in x for x in r.json()["requested_items"])
