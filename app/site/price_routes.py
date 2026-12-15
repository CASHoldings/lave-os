"""Client-facing prices, packs and the client's list (what they plan to send with their next collection)."""
from datetime import date

from fastapi import APIRouter, Cookie, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Service
from app.services import delivery, quote_notes
from app.services import repository as repo
from app.site.routes import render
from app.site.store import site_dependency

router = APIRouter(include_in_schema=False, dependencies=[Depends(site_dependency)])

PACK_GROUPS = [
    ("starter", "Everyday packs", "The week's essentials, cleaned together."),
    ("wardrobe", "Wardrobe packs", "Sets for the way you dress, season by season."),
    ("home", "Home packs", "Bedding, table linen and soft furnishings, refreshed together."),
    ("addon", "Add-ons", "Small extras to put with any order."),
]


def _atelier(request: Request):
    atelier = request.state.site.by_key["atelier"]
    return atelier, atelier.subnav[0]


def _list_entries(raw: str | None) -> dict[str, int]:
    return repo.parse_list(raw)


def _pack_group(pack, figures) -> str:
    if pack.kind == "starter":
        return "starter"
    if "add-on" in (pack.note or "").lower():
        return "addon"
    homes = [repo.department_of(s.product_category) == "home" for s, _ in figures["lines"]]
    return "home" if homes and all(homes) else "wardrobe"


def pack_view(db: Session) -> tuple[list[dict], list[dict]]:
    """Packs grouped for the website, plus the ones in season this month."""
    all_items = {s.id: s for s in repo.items(db, active_only=True)}
    month = date.today().month
    groups = {key: [] for key, *_ in PACK_GROUPS}
    in_season = []
    for p in repo.packs(db, online_only=True):
        fig = repo.pack_figures(p, all_items)
        if fig["unavailable"] or not fig["lines"] or len(fig["lines"]) < len(p.items or []):
            continue
        card = {"pack": p, **fig}
        groups[_pack_group(p, fig)].append(card)
        if month in (p.months or []):
            in_season.append(card)
    return [{"key": k, "title": t, "blurb": b, "cards": groups[k]} for k, t, b in PACK_GROUPS if groups[k]], in_season


@router.get("/prices/")
def prices_short():
    return RedirectResponse("/atelier/prices/", status_code=301)


@router.get("/packs/")
def packs_short():
    return RedirectResponse("/atelier/packs/", status_code=301)


@router.get("/atelier/prices/", response_class=HTMLResponse)
def prices(request: Request, q: str = "", lave_list: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    """Shop services: a card per page (Bundles first), with a search across every item."""
    atelier, clean = _atelier(request)
    entries = _list_entries(lave_list)
    return render(request, "site/prices.html", section=atelier, subnav=clean, crumb="Shop services", pages=repo.shop_pages(db),
                  price_of=repo.client_price, shop_url=repo.shop_url, rules=repo.rules(db), terms=delivery.public_terms(db),
                  in_list=entries, summary=repo.summarise(db, entries), query=q[:60])


@router.get("/atelier/prices/item/{slug}/")
def price_item(slug: str, db: Session = Depends(get_db)):
    """One item's place in the shop (links from Admin and old anchors)."""
    s = db.scalar(select(Service).where(Service.slug == slug, Service.active.is_(True), Service.show_online.is_(True)))
    if not s or not s.product_category:
        return RedirectResponse("/atelier/prices/", status_code=302)
    return RedirectResponse(repo.shop_url(s), status_code=302)


@router.get("/atelier/prices/{slug}/", response_class=HTMLResponse)
def price_page(slug: str, request: Request, lave_list: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    atelier, clean = _atelier(request)
    pages = repo.shop_pages(db)
    at = next((i for i, p in enumerate(pages) if p["slug"] == slug), None)
    if at is None:
        raise HTTPException(404)
    entries = _list_entries(lave_list)
    page = pages[at]
    crumbs = [("Home", "/"), (atelier.title, atelier.path), (clean.title, f"{atelier.path}{clean.slug}/"),
              ("Shop services", "/atelier/prices/"), (page["name"], request.url.path)]
    return render(request, "site/price_page.html", section=atelier, subnav=clean, crumbs=crumbs, shelf=page, pages=pages,
                  before=pages[at - 1] if at else None, after=pages[at + 1] if at + 1 < len(pages) else None,
                  price_of=repo.client_price, rules=repo.rules(db), terms=delivery.public_terms(db), in_list=entries,
                  summary=repo.summarise(db, entries))


@router.get("/atelier/packs/", response_class=HTMLResponse)
def packs(request: Request, lave_list: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    atelier, clean = _atelier(request)
    groups, in_season = pack_view(db)
    entries = _list_entries(lave_list)
    return render(request, "site/packs.html", section=atelier, subnav=clean, crumb="Bundles", groups=groups, in_season=in_season,
                  rules=repo.rules(db), terms=delivery.public_terms(db), in_list=entries, summary=repo.summarise(db, entries),
                  month_name=date.today().strftime("%B"))


@router.get("/atelier/list/", response_class=HTMLResponse)
def my_list(request: Request, error: str = "", lave_list: str | None = Cookie(default=None),
            lave_quote: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    atelier, clean = _atelier(request)
    summary = repo.summarise(db, _list_entries(lave_list))
    # Under the home minimum, booking is still open if the list reaches the drop-off minimum and members can drop off.
    blocked = summary.short_pence("home") and (summary.short_pence("dropoff") or not repo.dropoff_offered(db))
    return render(request, "site/list.html", section=atelier, subnav=clean, crumb="Your list", summary=summary,
                  list_blocked=blocked, rules=repo.rules(db), terms=delivery.public_terms(db),
                  minimum_pence=repo.minimums(db)["home"], quote_note=quote_notes.load(lave_quote), quote_name=repo.QUOTE_IT,
                  quote_error=error[:200], quote_max_photos=quote_notes.MAX_PHOTOS, quote_max_text=quote_notes.MAX_TEXT)


# The piece to quote: a description and up to three photos, kept with the list until booking (services/quote_notes.py)

@router.post("/atelier/list/quote/")
async def change_quote_note(request: Request, text: str = Form(""), remove: int = Form(-1),
                            photo: UploadFile | None = File(None), lave_quote: str | None = Cookie(default=None)):
    from urllib.parse import quote
    from app.services import accounts
    note = quote_notes.load(lave_quote)
    note["text"] = quote_notes.clean(text)
    if 0 <= remove < len(note["photos"]):
        note["photos"].pop(remove)
    error = ""
    data = await photo.read(quote_notes.MAX_PHOTO + 1) if photo is not None and photo.filename else b""
    if data:
        ip = request.client.host if request.client else "?"
        if len(note["photos"]) >= quote_notes.MAX_PHOTOS:
            error = f"You can add up to {quote_notes.MAX_PHOTOS} photos. Remove one to add another."
        elif not accounts.allow(f"quote-photo:{ip}", limit=30, window_seconds=60 * 60):
            error = "Too many photos sent from this connection. Try again in an hour."
        else:
            try:
                note["photos"].append(quote_notes.save_photo(data))
            except HTTPException as e:
                error = str(e.detail)
    response = RedirectResponse("/atelier/list/" + (f"?error={quote(error)}" if error else "") + "#quote", status_code=303)
    if quote_notes.has(note):
        response.set_cookie(quote_notes.COOKIE, quote_notes.dump(note), max_age=60 * 60 * 24 * 60, httponly=True,
                            samesite="lax", secure=request.url.scheme == "https", path="/")
    else:
        response.delete_cookie(quote_notes.COOKIE, path="/")
    return response


@router.get("/atelier/list/quote/photo/{index}")
def quote_photo(index: int, lave_quote: str | None = Cookie(default=None)):
    """The visitor's own photos only: names come from their cookie."""
    photos = quote_notes.load(lave_quote)["photos"]
    if not 0 <= index < len(photos):
        raise HTTPException(404, "Photo not found.")
    return FileResponse(quote_notes.photo_path(photos[index]), headers={"Cache-Control": "private, max-age=3600"})


@router.post("/atelier/list/")
def change_list(request: Request, action: str = Form("add"), kind: str = Form("item"), id: int = Form(0), qty: int = Form(1),
                back: str = Form("/atelier/list/"), lave_list: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    entries = _list_entries(lave_list)
    key = ("p" if kind == "pack" else "i") + str(id)
    if action == "clear":
        entries = {}
    elif action == "remove":
        entries.pop(key, None)
    elif action in ("add", "set"):
        if kind == "pack":
            from app.models import Pack
            ok = db.scalar(select(Pack.id).where(Pack.id == id, Pack.active.is_(True), Pack.show_online.is_(True)))
        else:
            ok = db.scalar(select(Service.id).where(Service.id == id, Service.active.is_(True), Service.show_online.is_(True),
                                                    Service.product_category != ""))
        if not ok:
            raise HTTPException(404, "That item isn't available.")
        qty = max(0, min(99, qty))
        entries[key] = min(99, entries.get(key, 0) + qty) if action == "add" else qty
        if entries[key] <= 0:
            entries.pop(key)
    summary = repo.summarise(db, entries)
    if "application/json" in request.headers.get("accept", ""):
        response = JSONResponse({"count": summary.count, "estimate_pence": summary.estimate_pence,
                                 "qty": entries.get(key, 0), "warnings": summary.warnings})
    else:
        safe_back = back if back.startswith("/") and not back.startswith("//") else "/atelier/list/"
        response = RedirectResponse(safe_back, status_code=303)
    if entries:
        response.set_cookie(repo.LIST_COOKIE, repo.dump_list(entries), max_age=60 * 60 * 24 * 60, httponly=True, samesite="lax",
                            secure=request.url.scheme == "https", path="/")
    else:
        response.delete_cookie(repo.LIST_COOKIE, path="/")
    if action == "clear":
        response.delete_cookie(quote_notes.COOKIE, path="/")
    return response


# Approving a changed order or a quote by link (services/quote_approval.py)

@router.get("/quote/{token}/", response_class=HTMLResponse)
def quote_page(token: str, request: Request, db: Session = Depends(get_db)):
    from app.services import quote_approval
    try:
        order, current = quote_approval.order_for(db, token)
    except HTTPException as e:
        return render(request, "site/quote_approval.html", error=e.detail, crumb="Approve your price", noindex=True)
    data = quote_approval.summary(db, order) if current else None
    db.rollback()  # the page only shows the settled figures
    return render(request, "site/quote_approval.html", order=order, current=current, data=data, token=token,
                  answered=quote_approval.answered(order), money_line=quote_approval.billing_line(data["balance"]) if data else "",
                  crumb="Approve your price", noindex=True)


@router.post("/quote/{token}/")
def quote_answer(token: str, request: Request, decision: str = Form(...), reason: str = Form(""),
                 db: Session = Depends(get_db)):
    from app.services import accounts, quote_approval
    ip = request.client.host if request.client else "?"
    if not accounts.allow(f"quote-answer:{ip}", limit=30, window_seconds=60 * 60):
        raise HTTPException(429, "Too many tries from this connection. Try again in an hour.")
    order, current = quote_approval.order_for(db, token)
    if not current:
        return RedirectResponse(f"/quote/{token}/", status_code=303)
    if decision == "approve":
        quote_approval.approve(db, order)
    elif decision == "decline":
        quote_approval.decline(db, order, reason)
    else:
        raise HTTPException(400, "Choose approve or decline.")
    return RedirectResponse(f"/quote/{token}/?done={decision}", status_code=303)


# A member's usual collection: "Bag ready? Yes / Skip" by link (services/standing.py)

@router.get("/usual-collection/{token}/", response_class=HTMLResponse)
def usual_collection_page(token: str, request: Request, answer: str = "", db: Session = Depends(get_db)):
    """Shows the collection. "Yes" from the email is recorded straight away (harmless if a mail scanner opens it);
    skipping always needs the button on this page."""
    from app.services import notices, standing
    try:
        b = standing.booking_for(db, token)
    except HTTPException as e:
        return render(request, "site/usual_collection.html", error=e.detail, crumb="Your usual collection", noindex=True)
    error = ""
    if answer == "yes" and b.status.value == "scheduled" and not b.member_reply:
        try:
            standing.answer(db, b, "yes")
            db.commit()
        except HTTPException as e:
            error = e.detail
    return render(request, "site/usual_collection.html", b=b, when=notices.when(b), token=token, error=error,
                  ask_skip=answer == "skip", answer_by=standing.answer_by(b), crumb="Your usual collection", noindex=True)


@router.post("/usual-collection/{token}/")
def usual_collection_answer(token: str, request: Request, reply: str = Form(...), db: Session = Depends(get_db)):
    from app.services import accounts, standing
    ip = request.client.host if request.client else "?"
    if not accounts.allow(f"usual-answer:{ip}", limit=30, window_seconds=60 * 60):
        raise HTTPException(429, "Too many tries from this connection. Try again in an hour.")
    b = standing.booking_for(db, token)
    standing.answer(db, b, reply)
    db.commit()
    return RedirectResponse(f"/usual-collection/{token}/", status_code=303)


# Partner buildings (concierge): the resident sign-up link (services/routes.py buildings)

@router.get("/buildings/{slug}/", response_class=HTMLResponse)
def building_page(slug: str, request: Request, db: Session = Depends(get_db)):
    from app.services import routes
    cfg = routes.config(db)
    b = routes.building_by_slug(cfg, slug)
    if not b or not cfg["enabled"]:
        raise HTTPException(404, "Not found")
    zone = routes.zone_for(cfg, b["postcodes"][0])
    info = routes.describe(cfg, zone)
    return render(request, "site/building.html", b=b, info=info, crumb=b["name"], noindex=True)
