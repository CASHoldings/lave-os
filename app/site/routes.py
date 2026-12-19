"""Public website, rendered on the server so pages arrive complete and fast."""
import hashlib
import re
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import CLIENT_COOKIE, peek_client
from app.plans import gbp
from app.site import seo
from app.services import shop

BASKET_COOKIE = "lave_basket"
from app.config import get_settings
from app.db import get_db
from app.models import WaitlistEntry
from app.site import catalogue, content
from app.site.content import slugify
from app.services.media import small_url
from app.site.store import site_dependency

TEMPLATES = Jinja2Templates(directory=Path(__file__).resolve().parent.parent / "templates")
TEMPLATES.env.filters["gbp"] = gbp
TEMPLATES.env.filters["gbp_whole"] = lambda pence: f"£{pence / 100:,.2f}"


def _bold(text: str):
    """Escape text, then turn **words** into bold. Used for short editable lines like the footer."""
    from markupsafe import Markup, escape
    return Markup(re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", str(escape(text or ""))))


TEMPLATES.env.filters["bold"] = _bold
from app.services.cutout import url_for as cutout_url  # noqa: E402
TEMPLATES.env.filters["cutout"] = cutout_url  # a product photo without its studio background, where there is one
TEMPLATES.env.filters["small"] = small_url  # the light copy of a photo, for cards, menus and tiles
# Bot checks on the sign-up and sign-in-link forms (services/bot_guard.py).
from app.services import bot_guard  # noqa: E402
TEMPLATES.env.globals["form_token"] = bot_guard.form_token
from app.site.content import COMPANY  # noqa: E402
TEMPLATES.env.globals["company"] = COMPANY
from app.services.repository import search_text as _search_text  # noqa: E402
TEMPLATES.env.globals["search_text"] = _search_text  # a price item's name plus its other names, for search
TEMPLATES.env.globals["cf_analytics_token"] = lambda: get_settings().cf_analytics_token
TEMPLATES.env.globals["turnstile_key"] = lambda: get_settings().turnstile_site_key if bot_guard.turnstile_on() else ""
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Site CSS/JS and the booking widget are cached for a year, so their ?v= number comes from their contents: any change
# gets a new URL. (lave.js was left out until 14 Dec 2026, so booking changes reached browsers late.)
ASSET_VERSION = hashlib.sha1(b"".join(
    (Path(__file__).resolve().parents[2] / "static" / f).read_bytes() for f in ("site/site.css", "site/site.js", "embed/lave.js")
)).hexdigest()[:10]

PERSONALS = ["women", "men", "children", "pets"]
HOMES = ["bedding", "drapery", "tableware", "furnishings"]
HOME_INTROS = {
    "bedding": "Sheets, duvets, pillows and blankets, laundered and finished to hotel standard.",
    "drapery": "Curtains and blinds, measured and cleaned with care for lining and fabric.",
    "tableware": "Table cloths, napkins and runners, crisply pressed for the next occasion.",
    "furnishings": "Sofa and chair covers, cushions, throws and rugs, refreshed for the home.",
}

router = APIRouter(include_in_schema=False, dependencies=[Depends(site_dependency)])
SOCIAL_ICONS = {name: icon for name, _url, icon in content.FOOTER["social"]}


def breadcrumbs(request: Request, ctx: dict) -> list[tuple[str, str]]:
    """Home / section / menu / page: every step is a link, and the last one is the page itself.

    Built from the page's section, sub-menu and title; a route can pass `crumb` (the page's own label) or a full
    `crumbs` list for pages outside the menus. The home page has none.
    """
    path = request.url.path
    if path == "/":
        return []
    if ctx.get("crumbs"):
        trail = list(ctx["crumbs"])
    else:
        trail = [("Home", "/")]
        section, sub = ctx.get("section"), ctx.get("subnav")
        if section:
            trail.append((section.title, section.path))
            if sub:
                trail.append((sub.title, f"{section.path}{sub.slug}/"))
    if trail[-1][1] != path:
        page = ctx.get("post") or ctx.get("product") or ctx.get("page")
        leaf = (ctx.get("crumb") or ctx.get("item") or ctx.get("heading")
                or getattr(page, "title", None) or getattr(page, "name", None))
        if leaf:
            trail.append((str(leaf), path))
    return trail


# The sign-up box stays off pages where someone is busy with a form (booking, paying, signing in, writing to us), on
# the policies, on the Apothecary page (it has its own waitlist), and for signed-in clients.
SIGNUP_HIDDEN = ("/account/", "/book/", "/basket/", "/checkout/", "/atelier/list/", "/contact/", "/policies/")


def show_signup(path: str, viewer) -> bool:
    return not viewer and path != "/apothecary/" and not path.startswith(SIGNUP_HIDDEN)


def render(request: Request, template: str, status_code: int = 200, **ctx) -> HTMLResponse:
    viewer = peek_client(request.cookies.get(CLIENT_COOKIE))
    basket_count = sum(shop.parse_basket(request.cookies.get(BASKET_COOKIE)).values())
    from app.services.repository import LIST_COOKIE, parse_list
    list_count = sum(parse_list(request.cookies.get(LIST_COOKIE)).values())
    site = request.state.site
    footer = dict(site.docs["footer"], social=[dict(x, icon=SOCIAL_ICONS.get(x["name"], "")) for x in site.docs["footer"]["social"]],
                  anagram=site.brand["anagram"])
    base = {
        "site": site,
        "viewer": {"first_name": viewer.get("fn", "")} if viewer else None,
        "basket_count": basket_count, "list_count": list_count,
        "sections": site.sections, "section": None, "subnav": None, "slug": slugify, "footer": footer,
        "logo_navy": site.brand["logo_navy"], "logo_white": site.brand["logo_white"], "favicon": site.brand["favicon"],
        "year": date.today().year,
        "asset_version": ASSET_VERSION, "image_url": catalogue.image_url,
        "site_url": get_settings().site_url.rstrip("/"),
        "concierge_on": get_settings().concierge_enabled,
        # One address per page for search engines (no ?query), its description, and the share image.
        "canonical": get_settings().site_url.rstrip("/") + request.url.path,
        "meta_description": seo.DESCRIPTIONS.get(request.url.path, ""),
        "og_default": seo.OG_IMAGE, "jsonld": seo.jsonld,
        "signup": site.docs["signup"] if show_signup(request.url.path, viewer) else None,
    }
    base["crumbs"] = breadcrumbs(request, ctx)
    return TEMPLATES.TemplateResponse(request, template, {**base, **{k: v for k, v in ctx.items() if k != "crumbs"}},
                                      status_code=status_code)


def staff_viewer(request: Request, db: Session):
    """The LAVE team member looking at the website, if they're signed in to LAVE OS (not drivers), else None."""
    from app.auth import STAFF_COOKIE, _decode_session
    from app.models import StaffRole, StaffUser
    token = request.cookies.get(STAFF_COOKIE)
    if not token:
        return None
    try:
        claims = _decode_session(token, "staff")
    except HTTPException:
        return None
    staff = db.get(StaffUser, int(claims["sub"])) if not claims.get("lim") else None
    return staff if staff and staff.active and staff.role != StaffRole.driver else None


def resell_page(request: Request, section, db: Session) -> HTMLResponse:
    """Atelier → Rehome → Resell: an editorial banner, then the pieces grouped by category (each group can open with a
    photo banner), Filter & Sort, and the service strip."""
    from app.services import resell
    q = request.query_params
    category, condition, sort = q.get("category", ""), q.get("condition", ""), q.get("sort", "featured")
    preview = staff_viewer(request, db) is not None  # the team also sees hidden pieces, marked Hidden
    found = resell.pieces(db, category, condition, sort, online_only=not preview)
    page = request.state.site.page("resell")
    groups = []
    if sort == "featured" and not category:
        for c in page["categories"]:
            members = [p for p in found if p.category == c["key"]]
            if members:
                groups.append({**c, "pieces": members})
    else:
        banner = next((c for c in page["categories"] if c["key"] == category), None)
        groups = [{**(banner or {"key": "", "title": "", "banner_image": "", "banner_label": ""}), "pieces": found}] if found else []
    filtered = bool(category or condition or sort != "featured")
    from app.site.content import ITEM_INTROS
    return render(request, "site/resell.html", section=section, subnav=next(s for s in section.subnav if s.slug == "rehome"),
                  item="Resell", page=page, groups=groups, count=len(found), intro=ITEM_INTROS[("atelier", "rehome", "resell")],
                  categories=resell.CATEGORIES, conditions=resell.CONDITIONS, sorts=resell.SORTS,
                  chosen={"category": category, "condition": condition, "sort": sort}, filtered=filtered,
                  condition_names=resell.CONDITION_NAMES, preview=preview,
                  any_pieces=bool(found) or bool(resell.pieces(db, online_only=not preview)))


@router.get("/atelier/rehome/resell/{slug}/", response_class=HTMLResponse)
def resell_piece(request: Request, slug: str, db: Session = Depends(get_db)):
    from app.services import resell
    from app.services.content import render_markdown
    piece = resell.by_slug(db, slug, include_hidden=staff_viewer(request, db) is not None)
    if not piece:
        raise HTTPException(404)
    section = _section(request, "atelier")
    site_url = get_settings().site_url.rstrip("/")
    return render(request, "site/resell_piece.html", section=section, subnav=next(s for s in section.subnav if s.slug == "rehome"),
                  piece=piece, condition_names=resell.CONDITION_NAMES, category_names=resell.CATEGORY_NAMES,
                  md=render_markdown,
                  crumbs=[("Home", "/"), ("Atelier", "/atelier/"), ("Rehome", "/atelier/rehome/"),
                          ("Resell", "/atelier/rehome/resell/"), (piece.title, f"/atelier/rehome/resell/{piece.slug}/")],
                  piece_jsonld=seo.jsonld(seo.resale_piece(site_url, piece)),
                  piece_image_abs=seo.absolute(site_url, (piece.images or [""])[0]))


def _section(request: Request, key: str):
    section = request.state.site.by_path.get(key)
    if not section:
        raise HTTPException(404)
    return section


@router.get("/", response_class=HTMLResponse)
def home(request: Request):
    site_url = get_settings().site_url.rstrip("/")
    return render(request, "site/home.html", home=request.state.site.docs["home"],
                  business_jsonld=seo.business(site_url, request.state.site.docs["footer"]["social"]))


@router.get("/robots.txt")
def robots():
    base = get_settings().site_url.rstrip("/")
    text = ("User-agent: *\nDisallow: /admin\nDisallow: /api/\nDisallow: /account/\nDisallow: /basket/\n"
            "Disallow: /checkout/\nDisallow: /search/\n\nSitemap: " + base + "/sitemap.xml\n")
    return Response(text, media_type="text/plain")


@router.get("/sitemap.xml")
def sitemap(request: Request, db: Session = Depends(get_db)):
    from xml.sax.saxutils import escape

    from app.models import Service
    from app.services import content as cms

    site = request.state.site
    # Only pages worth finding: not /book/ (it asks you to sign in), nor pages still being written.
    has_posts = bool(cms.published(db, limit=1))
    paths = ["/", "/contact/", "/policies/", *(["/laveworld/knowledge/"] if has_posts else []),
             *[f"/policies/{slug}/" for slug in ("terms", "cancellation", "garment-care", "privacy", "cookies")]]
    for s in site.sections:
        paths.append(s.path)
        for n in s.subnav:
            paths.append(f"{s.path}{n.slug}/")
    from app.services import repository as repo
    paths += ["/atelier/prices/", "/atelier/packs/", "/memberships/living/"]
    paths += [f"/atelier/prices/{p['slug']}/" for p in repo.shop_pages(db)]
    counts = repo.collection_counts(db)
    paths += [f"/atelier/clean/{c}/" for c in repo.COLLECTION_PAGES if counts.get(c)]
    paths += [f"/atelier/clean/{c}/{p['slug']}/" for c in repo.COLLECTION_PAGES if counts.get(c) for p in repo.shop_pages(db, c)]
    paths += [f"/apothecary/products/{p.slug}/" for p in shop.products(db)]
    # Events live on their own pages under LAVE Experiences; the rest of the Journal under /journal/.
    # Finished events are noindex (event.html), so they stay out too.
    from app.services import experiences as exp
    paths += [f"/memberships/access/upcoming-events/{p.slug}/" if p.kind == "event" else f"/journal/{p.slug}/"
              for p in cms.published(db, limit=1000) if not (p.kind == "event" and exp.is_past(p))]
    from app.services import resell
    if pieces := resell.pieces(db):  # the Resell page counts once it has pieces
        paths += ["/atelier/rehome/resell/", *[f"/atelier/rehome/resell/{p.slug}/" for p in pieces]]
    if not has_posts:  # the Journal stays out of search until it has stories
        paths = [p for p in paths if p != "/laveworld/knowledge/"]
    base = get_settings().site_url.rstrip("/")
    urls = "".join(f"<url><loc>{escape(base + p)}</loc></url>" for p in dict.fromkeys(paths))
    return Response('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    + urls + "</urlset>", media_type="application/xml")


@router.get("/search/", response_class=HTMLResponse)
def search(request: Request, q: str = "", db: Session = Depends(get_db)):
    """Search services and menu pages by name."""
    q = q.strip()
    services, pages = [], []
    if len(q) >= 2:
        needle = q.lower()
        from app.services import repository as repo
        services = repo.search(db, needle)
        for sec in request.state.site.sections:
            for sub in sec.subnav:
                for col in sub.columns:
                    for label, href in col.items(sec.path, sub.slug):
                        if needle in label.lower() or needle in col.title.lower():
                            pages.append((f"{sec.title} · {sub.title}", label, href))
    from app.services import repository as repo
    return render(request, "site/search.html", q=q, services=services, pages=pages[:12], crumb="Search",
                  price_of=repo.client_price, shop_url=repo.shop_url, in_list=repo.parse_list(request.cookies.get(repo.LIST_COOKIE)))


@router.post("/waitlist/")
def join_waitlist(first_name: str = Form(""), surname: str = Form(""), email: str = Form(""), source: str = Form(""),
                  website: str = Form(""), db: Session = Depends(get_db)):
    if website:  # honeypot filled in: a bot
        return RedirectResponse("/apothecary/?waitlist=joined#waitlist", status_code=303)
    email = email.strip().lower()
    if not first_name.strip() or not EMAIL_RE.match(email):
        return RedirectResponse("/apothecary/?waitlist=error#waitlist", status_code=303)
    if not db.scalar(select(WaitlistEntry).where(WaitlistEntry.email == email)):
        db.add(WaitlistEntry(first_name=first_name.strip()[:120], surname=surname.strip()[:120], email=email[:255],
                             source=source.strip()[:60]))
        db.commit()
    return RedirectResponse("/apothecary/?waitlist=joined#waitlist", status_code=303)


@router.post("/subscribe/")
def subscribe(request: Request, email: str = Form(""), page: str = Form(""), website: str = Form(""),
              db: Session = Depends(get_db)):
    """The sign-up box at the bottom of the site. Answers in JSON for the box's script; `confirm` says whether
    Klaviyo has it, and so will email them to confirm."""
    from fastapi.responses import JSONResponse
    from app.services import accounts, newsletter
    if website:  # honeypot filled in: a bot
        return {"ok": True, "confirm": newsletter.configured()}
    email = email.strip().lower()
    if len(email) > 255 or not EMAIL_RE.match(email):
        return JSONResponse({"detail": "Please enter a valid email address."}, status_code=400)
    if not accounts.allow("newsletter:" + (request.client.host if request.client else "?"), 10, 3600):
        return JSONResponse({"detail": "Too many tries. Please try again later."}, status_code=429)
    entry = newsletter.subscribe(db, email, page if page.startswith("/") else "")
    return {"ok": True, "confirm": bool(entry.sent_to_klaviyo_at)}


@router.get("/atelier/services/{slug}/")
def service_page(slug: str, db: Session = Depends(get_db)):
    """Items live on the price list now; old service pages point at the item that replaced them."""
    from app.models import Service
    service = db.scalar(select(Service).where(Service.slug == slug))
    if service and service.replaced_by_id:
        service = db.get(Service, service.replaced_by_id)
    if not service or not service.product_category or not service.active or not service.show_online:
        raise HTTPException(404)
    from app.services.repository import shop_url
    return RedirectResponse(shop_url(service), status_code=301)


@router.get("/{section_key}/", response_class=HTMLResponse)
def section_page(request: Request, section_key: str, waitlist: str = "", db: Session = Depends(get_db)):
    section = _section(request, section_key)
    site = request.state.site
    if section.key == "membership":
        from app.services import journey
        return render(request, "site/membership.html", section=section, page=site.page("membership"), plans=site.plans,
                      founding=journey.founding_places(db),
                      compare=site.docs["plans"]["compare"], extras=site.docs["plans"]["extras"],
                      membership_jsonld=seo.jsonld(seo.memberships(get_settings().site_url.rstrip("/"), site.plans)))
    if section.key == "atelier":
        from app.services import repository as repo
        return render(request, "site/atelier.html", section=section, page=site.page("atelier"), plans=site.plans,
                      counts=repo.collection_counts(db))
    if section.key == "laveworld":
        raise HTTPException(404)  # served by journal_routes
    raise HTTPException(404)


@router.get("/{section_key}/{sub_slug}/", response_class=HTMLResponse)
def subnav_page(request: Request, section_key: str, sub_slug: str):
    section = _section(request, section_key)
    sub = next((s for s in section.subnav if s.slug == sub_slug), None)
    if not sub:
        raise HTTPException(404)
    return render(request, "site/subnav.html", section=section, subnav=sub, item=None)


@router.get("/atelier/clean/{collection}/{slug}/", response_class=HTMLResponse)
def collection_category(request: Request, collection: str, slug: str, db: Session = Depends(get_db)):
    """One category of a Clean collection (Women → Dresses): the same tile page as Shop services, that collection's items only."""
    from app.services import delivery
    from app.services import repository as repo
    if collection not in repo.COLLECTION_PAGES:
        raise HTTPException(404)
    section = _section(request, "atelier")
    pages = repo.shop_pages(db, collection)
    at = next((i for i, p in enumerate(pages) if p["slug"] == slug), None)
    if at is None:
        raise HTTPException(404)
    entries = repo.parse_list(request.cookies.get(repo.LIST_COOKIE))
    clean = section.subnav[0]
    base = f"/atelier/clean/{collection}/"
    crumbs = [("Home", "/"), (section.title, section.path), (clean.title, f"{section.path}{clean.slug}/"),
              (collection.capitalize(), base), (pages[at]["name"], request.url.path)]
    return render(request, "site/price_page.html", section=section, subnav=clean, crumbs=crumbs, shelf=pages[at], pages=pages,
                  before=pages[at - 1] if at else None, after=pages[at + 1] if at + 1 < len(pages) else None,
                  shop_base=base, shop_title=collection.capitalize(),
                  price_of=repo.client_price, rules=repo.rules(db), terms=delivery.public_terms(db), in_list=entries,
                  summary=repo.summarise(db, entries))


@router.get("/{section_key}/{sub_slug}/{item_slug}/", response_class=HTMLResponse)
def item_page(request: Request, section_key: str, sub_slug: str, item_slug: str, db: Session = Depends(get_db)):
    section = _section(request, section_key)
    from app.services import repository as repo
    if section.key == "atelier" and sub_slug == "clean" and item_slug in repo.COLLECTION_PAGES:
        personal = item_slug in PERSONALS
        intros = request.state.site.page("atelier")["collections"]
        entries = repo.parse_list(request.cookies.get(repo.LIST_COOKIE))
        return render(request, "site/collection.html", section=section, subnav=section.subnav[0], item=item_slug.capitalize(),
                      current=item_slug, collections=PERSONALS if personal else HOMES, personal=personal,
                      intro=intros.get(item_slug) or HOME_INTROS.get(item_slug, ""),
                      pages=repo.shop_pages(db, item_slug), summary=repo.summarise(db, entries))
    if section.key == "atelier" and sub_slug == "rehome" and item_slug == "resell":
        return resell_page(request, section, db)
    sub = next((s for s in section.subnav if s.slug == sub_slug), None)
    item = next((link for s in ([sub] if sub else []) for c in s.columns for link in c.labels if slugify(link) == item_slug), None)
    if not item:
        raise HTTPException(404)
    from app.site.content import ITEM_INTROS
    return render(request, "site/subnav.html", section=section, subnav=sub, item=item,
                  item_intro=ITEM_INTROS.get((section.key, sub.slug, item_slug), ""))
