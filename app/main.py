import re
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import get_settings
from app.routers import client, guest, public, staff
from app.site import account_routes as site_accounts
from app.site import routes as site
from app.site import journal_routes as site_journal
from app.site import price_routes as site_prices
from app.site import shop_routes as site_shop
from app.site import journey_routes as site_journey
from app.services import storage
from app.services.media import UPLOAD_NAME

STATIC = Path(__file__).resolve().parent.parent / "static"
# Other addresses LAVE owns, sent on to the main one.
OTHER_DOMAINS = {"lavelondon.co.uk", "www.lavelondon.co.uk"}
YEAR, DAY = 365 * 86400, 86400


def cache_rule(path: str, versioned: bool) -> str | None:
    if path == "/admin":
        return "no-cache"  # always check for a newer dashboard, which points at the new ?v= files
    if path.startswith(("/static/", "/admin/assets/", "/embed/")):
        if versioned:
            return f"public, max-age={YEAR}, immutable"  # a change gets a new ?v= number
        if "/fonts/" in path:
            return f"public, max-age={30 * DAY}"
        return f"public, max-age={DAY}"
    if path.startswith("/media/"):
        # Uploaded photos (and their small copies) never change. The bundled price-list photos can, when a new set
        # ships, so they're kept a day.
        return f"public, max-age={30 * DAY if UPLOAD_NAME.match(path.rsplit('/', 1)[-1]) else DAY}"
    return None


# Addresses only bots ask for: hidden files (/.env, /.git/…), PHP scripts and WordPress logins, admin tools.
# /.well-known/ (site verification) and old /wp-content/uploads/ image links are real and pass through.
PROBE = re.compile(r"(^|/)\.(?!well-known/)[^/]+|\.(php\d?|asp|aspx|jsp|cgi|sql|bak|env|ini|yml|yaml|log)/?$"
                   r"|^/(wp-admin|wp-includes|wp-login|xmlrpc|phpmyadmin|pma|cgi-bin|vendor|server-status)(/|$)", re.I)


def is_probe(path: str) -> bool:
    return bool(PROBE.search(path))


# Sent with every response. /embed/ pages are made to sit inside other sites, so only they may be framed elsewhere.
SECURITY_HEADERS = {
    "strict-transport-security": "max-age=31536000",
    "x-content-type-options": "nosniff",
    "referrer-policy": "strict-origin-when-cross-origin",
}


def security_headers(path: str) -> dict[str, str]:
    headers = dict(SECURITY_HEADERS)
    if not path.startswith("/embed/"):
        headers["x-frame-options"] = "SAMEORIGIN"
    return headers


class HeadAsGet:
    """Answer HEAD wherever GET works: uptime monitors and link checkers ask with HEAD, and FastAPI's GET routes
    would otherwise say 405. The page is made as for GET and only its headers are sent. /media/ answers HEAD itself."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "HEAD" or scope["path"].startswith("/media/"):
            return await self.app(scope, receive, send)

        async def headers_only(message):
            if message["type"] == "http.response.body":
                if not message.get("more_body", False):
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
                return
            await send(message)

        await self.app(dict(scope, method="GET"), receive, headers_only)


def slash_redirect(request: Request, response) -> RedirectResponse | None:
    """Starlette adds a missing trailing slash with a temporary 307. For pages, make it one permanent 301, straight
    to an old WordPress address's new home when there is one (/about-lave → /laveworld/story/, not via /about-lave/)."""
    if response.status_code != 307 or request.method not in ("GET", "HEAD") or request.url.path.startswith("/api/"):
        return None
    path = request.url.path
    if urlparse(response.headers.get("location", "")).path != path + "/":
        return None
    from app.site.redirects import fixed_target
    target = fixed_target(path)
    if not target:
        query = f"?{request.url.query}" if request.url.query else ""
        target = path + "/" + query
    return RedirectResponse(target, status_code=301)


def create_app() -> FastAPI:
    settings = get_settings()
    settings.check_production_safety()
    # The API description (/openapi.json) lists every staff endpoint, so it's only published in development.
    app = FastAPI(title="LAVE OS", version="0.1.0", docs_url="/api/docs" if settings.is_dev else None, redoc_url=None,
                  openapi_url="/openapi.json" if settings.is_dev else None)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def own_slot_hold(request: Request, call_next):
        # A visitor's own held slots don't count against them (app/services/slots.py).
        from app.services import slots as slot_svc
        slot_svc.OWN_HOLD.set(request.cookies.get(slot_svc.HOLD_COOKIE))
        return await call_next(request)

    @app.middleware("http")
    async def cache_times(request: Request, call_next):
        # Tell browsers how long they can keep files without asking again.
        response = await call_next(request)
        if response.status_code in (200, 304) and "cache-control" not in response.headers:
            if rule := cache_rule(request.url.path, bool(request.query_params.get("v"))):
                response.headers["cache-control"] = rule
        if request.url.path.startswith("/static/site/fonts/"):
            # Stripe's card form loads the site font from its own frame (js.stripe.com).
            response.headers["access-control-allow-origin"] = "https://js.stripe.com"
        return response

    @app.middleware("http")
    async def page_headers(request: Request, call_next):
        response = await call_next(request)
        if better := slash_redirect(request, response):
            response = better
        for name, value in security_headers(request.url.path).items():
            response.headers.setdefault(name, value)
        return response

    @app.middleware("http")
    async def turn_away_probes(request: Request, call_next):
        # Bots try addresses like /.env, /wp-login.php and /.git/config in bursts. They get a plain "not found"
        # straight away, without using a database connection.
        if is_probe(request.url.path):
            return PlainTextResponse("Not found", status_code=404)
        return await call_next(request)

    @app.middleware("http")
    async def report_errors(request: Request, call_next):
        # Anything that fails with a 500 is emailed to the founder (services/alerts.py), then handled as before.
        try:
            return await call_next(request)
        except Exception as exc:
            import traceback
            from app.services import alerts
            alerts.report("Website error", f"{request.method} {request.url.path}: {exc!r}\n\n"
                                           f"{''.join(traceback.format_exception(exc))[-4000:]}")
            raise

    @app.middleware("http")
    async def one_address(request: Request, call_next):
        # www.lavelondon.com and lavelondon.co.uk → lavelondon.com, so search engines see a single site.
        host = request.headers.get("host", "")
        if request.url.path == "/healthz":
            return await call_next(request)  # Render's health check can arrive under any of the addresses
        if host.split(":")[0] in OTHER_DOMAINS:
            main = urlparse(settings.site_url)
            return RedirectResponse(str(request.url.replace(scheme=main.scheme, netloc=main.netloc)), status_code=301)
        if host.startswith("www."):
            return RedirectResponse(str(request.url.replace(netloc=host[4:])), status_code=301)
        return await call_next(request)

    app.add_middleware(HeadAsGet)  # last added, so it runs first: everything after sees a GET

    app.include_router(public.router)
    app.include_router(client.router)
    app.include_router(guest.router)
    app.include_router(staff.router)
    from app.routers import concierge
    app.include_router(concierge.router)
    app.include_router(concierge.staff_router)

    @app.get("/healthz", include_in_schema=False)
    def health():
        # Render restarts the app if this fails, so check the database too.
        from sqlalchemy import text
        from app.db import engine
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse({"ok": False}, status_code=503)
        return {"ok": True}

    # Embeds loaded by WordPress, and the staff dashboard.
    app.mount("/embed", StaticFiles(directory=STATIC / "embed"), name="embed")
    app.mount("/admin/assets", StaticFiles(directory=STATIC / "admin"), name="admin-assets")

    @app.get("/admin", include_in_schema=False)
    def admin_index():
        return FileResponse(STATIC / "admin" / "index.html")

    app.mount("/static/site", StaticFiles(directory=STATIC / "site"), name="site-assets")

    # What each tag's QR code opens: the piece in the admin (services/tracking.py). Short, so the code stays small.
    @app.get("/t/{code}", include_in_schema=False)
    def tag_link(code: str):
        clean = re.sub(r"[^A-Za-z0-9-]", "", code)[:30].upper()
        return RedirectResponse(f"/admin#/tag/{clean}?scan=1", status_code=302)

    # Library photos (uploads, journal covers, page images), from photo storage, and the price-list photos that ship
    # with the code.
    @app.api_route("/media/{name:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def media_file(name: str):
        if not (path := storage.find(name)):
            raise StarletteHTTPException(404)
        return FileResponse(path)

    if settings.env != "test":
        import threading
        # Evening-before booking reminders.
        from app.services.notices import reminder_loop
        threading.Thread(target=reminder_loop, daemon=True).start()
        if settings.storage_bucket:
            # Photos still on the old image disk go into the bucket, in the background so the website starts at once.
            threading.Thread(target=storage.move_from_disk, args=(settings.media_path,), daemon=True).start()
        else:
            # Slim down oversized photos already in the folder, in the background.
            from app.services.media import slim_library
            settings.media_path.mkdir(parents=True, exist_ok=True)
            threading.Thread(target=slim_library, args=(settings.media_path,), daemon=True).start()

    if settings.is_dev:
        # Local preview of the WordPress pages, with a stand-in for the connector plugin's SSO token.
        from datetime import datetime, timedelta, timezone

        import jwt

        @app.get("/api/dev/wp-token", include_in_schema=False)
        def dev_wp_token(email: str = "guest@lavelondon.com", wp_id: int = 1001, first_name: str = "Stanley"):
            now = datetime.now(timezone.utc)
            claims = {"iss": "lave-wp", "sub": str(wp_id), "email": email, "first_name": first_name,
                      "iat": now, "exp": now + timedelta(minutes=15)}
            return {"token": jwt.encode(claims, settings.wp_sso_secret, algorithm="HS256")}

        app.mount("/dev", StaticFiles(directory=STATIC / "dev", html=True), name="dev")

    def not_found_page(request: Request):
        """Forward an old WordPress link, or render the LAVE "not found" page. Uses the database, so it runs in a worker
        thread: waiting here for a connection must never hold up the rest of the website."""
        from app.db import get_db
        from app.site import redirects, store
        from app.site.routes import render
        sessions = request.app.dependency_overrides.get(get_db, get_db)()
        db = next(sessions)
        try:
            target = redirects.resolve(request.url.path, db)
            if target:
                return RedirectResponse(target, status_code=301)
            request.state.site = store.load(db)
        finally:
            sessions.close()
        return render(request, "site/not_found.html", status_code=404, crumb="Page not found")

    @app.exception_handler(StarletteHTTPException)
    async def not_found(request: Request, exc: StarletteHTTPException):
        path = request.url.path
        if exc.status_code != 404 or path.startswith(("/api/", "/admin", "/embed/", "/static/")) or is_probe(path):
            return await http_exception_handler(request, exc)
        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(not_found_page, request)

    # Last: the website's /{section}/ routes would otherwise shadow the paths above.
    app.include_router(site_accounts.router)
    app.include_router(site_shop.router)
    app.include_router(site_prices.router)
    app.include_router(site_journal.router)
    app.include_router(site_journey.router)
    app.include_router(site.router)
    return app


app = create_app()
