"""Launch: old WordPress addresses, the not-found page, settings for the host, and the release step."""
import json

from sqlalchemy import select

from app.config import Settings


def test_old_wordpress_addresses_redirect(api):
    cases = {
        "/contact-us/": "/contact/",
        "/premium-dry-cleaning-for-her/": "/atelier/clean/women/",
        "/collection/collection-booking-slot-2026-09-21-on-10am-11am/": "/book/",
        "/membership-account/membership-levels/": "/memberships/plans/",
        "/product/lave-elevate/": "/memberships/plans/",
        "/product/leather-blazer-dry-cleaning-luxury-care-for-structured-style/": "/atelier/prices/leather-suede-wax-and-fur/#leather-jacket",
        "/product/something-retired/": "/atelier/prices/",
        "/product-tag/boys/": "/atelier/clean/children/",
        "/product-tag/cashmere/": "/search/?q=cashmere",
        "/portfolio/venenatis-nam-phasellus/": "/",
        "/blog/the-human-touch-in-a-digital-world/": "/laveworld/knowledge/",
    }
    for old, new in cases.items():
        r = api.get(old, follow_redirects=False)
        assert r.status_code == 301 and r.headers["location"] == new, (old, r.status_code, r.headers.get("location"))
        assert api.get(old.split("#")[0]).status_code == 200, old


def test_missing_slash_still_arrives(api):
    r = api.get("/privacy-policy")
    assert r.status_code == 200 and r.url.path == "/policies/privacy/"


def test_real_pages_win_over_redirects(api):
    assert api.get("/atelier/", follow_redirects=False).status_code == 200
    assert api.get("/policies/", follow_redirects=False).status_code == 200


def test_not_found_page(api):
    r = api.get("/nothing-here/")
    assert r.status_code == 404 and "couldn't find that page" in r.text and "<footer" in r.text
    assert api.get("/atelier/nonsense/").status_code == 404
    assert api.get("/api/nothing").json() == {"detail": "Not Found"}  # the API still answers in JSON


def test_copied_images_keep_their_old_address(db_session, api):
    from app.models import Media
    with db_session() as db:
        db.add(Media(url="/media/202610-abc.webp", filename="coat.webp", source_url="https://lavelondon.com/wp-content/uploads/2025/06/coat.webp"))
        db.commit()
    r = api.get("/wp-content/uploads/2025/06/coat.webp", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/media/202610-abc.webp"
    assert api.get("/wp-content/uploads/2025/06/missing.webp", follow_redirects=False).status_code == 404


def test_host_database_address_uses_psycopg():
    s = Settings(database_url="postgresql://u:p@db.internal/lave")
    assert s.database_url == "postgresql+psycopg://u:p@db.internal/lave"
    assert Settings(database_url="postgres://u:p@h/d").database_url.startswith("postgresql+psycopg://")
    assert Settings(media_dir="/var/data/media").media_path.as_posix() == "/var/data/media"


def test_health_check(api):
    assert api.get("/healthz").json() == {"ok": True}


def test_robots_and_sitemap(api):
    robots = api.get("/robots.txt").text
    assert "Disallow: /admin" in robots and "Sitemap: http://localhost:8000/sitemap.xml" in robots
    sm = api.get("/sitemap.xml")
    assert sm.headers["content-type"].startswith("application/xml")
    for path in ("/atelier/", "/apothecary/wash/", "/memberships/plans/", "/laveworld/story/", "/atelier/prices/", "/atelier/packs/", "/atelier/clean/bedding/"):
        assert f"http://localhost:8000{path}" in sm.text
    # Every address in the sitemap answers.
    import re
    for loc in re.findall(r"<loc>http://localhost:8000([^<]+)</loc>", sm.text):
        assert api.get(loc.replace("&amp;", "&")).status_code == 200, loc


def test_www_goes_to_the_main_address(api):
    r = api.get("/atelier/?x=1", headers={"host": "www.lavelondon.com"}, follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "http://lavelondon.com/atelier/?x=1"


def test_release_waits_for_a_starting_database(monkeypatch):
    from sqlalchemy.exc import OperationalError
    from app import release

    real, attempts = release.engine, []

    class StartingEngine:
        def connect(self):
            attempts.append(1)
            if len(attempts) < 3:
                raise OperationalError("SELECT 1", {}, Exception("Connection refused"))
            return real.connect()

    monkeypatch.setattr(release, "engine", StartingEngine())
    monkeypatch.setattr(release.time, "sleep", lambda seconds: None)
    release.wait_for_database(timeout=60, every=0)
    assert len(attempts) == 3


def test_test_email_button(api, staff_headers, monkeypatch):
    from app.config import get_settings
    from app.services import mailer

    status = api.get("/api/staff/email", headers=staff_headers).json()
    assert status["configured"] is False and status["send_to"] == "admin@lavelondon.com"
    r = api.post("/api/staff/email/test", headers=staff_headers)
    assert r.status_code == 502 and "isn't set up" in r.json()["detail"]

    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout): sent.append((host, port))
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self): pass
        def login(self, user, password): sent.append(("login", user))
        def send_message(self, msg): sent.append(("to", msg["To"], msg["Reply-To"]))

    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.sendgrid.net")
    monkeypatch.setattr(get_settings(), "smtp_user", "apikey")
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    assert api.post("/api/staff/email/test", headers=staff_headers).json() == {"sent_to": "admin@lavelondon.com"}
    assert ("smtp.sendgrid.net", 587) in sent and ("login", "apikey") in sent

    # Any address can be typed in, to check mail reaches outside inboxes; a bad one is refused before sending.
    r = api.post("/api/staff/email/test", json={"to": "someone@gmail.com"}, headers=staff_headers)
    assert r.json() == {"sent_to": "someone@gmail.com"} and sent[-1][1] == "someone@gmail.com"
    assert api.post("/api/staff/email/test", json={"to": None}, headers=staff_headers).json() == {"sent_to": "admin@lavelondon.com"}
    assert api.post("/api/staff/email/test", json={"to": "not-an-address"}, headers=staff_headers).status_code == 422

    class RejectingSMTP(FakeSMTP):
        def login(self, user, password):
            import smtplib
            raise smtplib.SMTPAuthenticationError(535, b"Authentication failed")

    monkeypatch.setattr(mailer.smtplib, "SMTP", RejectingSMTP)
    r = api.post("/api/staff/email/test", headers=staff_headers)
    assert r.status_code == 502 and "username or password" in r.json()["detail"]


def test_contact_messages_can_be_replied_to(api, monkeypatch):
    from app.config import get_settings
    from app.services import accounts, mailer
    accounts.reset_limits()
    got = []
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, reply_to=None, raise_errors=False: got.append((to, reply_to)))
    api.post("/contact/", data={"name": "Ada", "email": "ada@example.com", "topic": "Something else", "message": "Hello"})
    assert got == [("hello@lavelondon.com", "ada@example.com")]


def test_one_address_for_sending_and_contact(monkeypatch):
    from app.config import Settings
    assert Settings().contact_address == "hello@lavelondon.com"
    assert Settings(mail_from="LAVE <care@lavelondon.com>").contact_address == "care@lavelondon.com"


def test_reset_admin_password_from_the_command_line(db_session, api, monkeypatch):
    import pytest
    from app import reset_password
    monkeypatch.setattr(reset_password, "SessionLocal", db_session)
    assert "Password changed for admin@lavelondon.com" in reset_password.reset(" Admin@LaveLondon.com ", "a-brand-new-password")
    ok = api.post("/api/staff/auth/login", json={"email": "admin@lavelondon.com", "password": "a-brand-new-password"})
    assert ok.status_code == 200
    with pytest.raises(SystemExit):
        reset_password.reset("nobody@lavelondon.com", "a-brand-new-password")


def test_staff_forgot_password_by_email(api):
    import re
    from app.services import accounts, mailer
    accounts.reset_limits()
    mailer.OUTBOX.clear()
    # Same answer whether or not the email is a staff account.
    assert api.post("/api/staff/auth/forgot", json={"email": "nobody@lavelondon.com"}).json() == {"ok": True}
    assert not mailer.OUTBOX
    assert api.post("/api/staff/auth/forgot", json={"email": "Admin@lavelondon.com"}).json() == {"ok": True}
    mail = mailer.OUTBOX[0]
    assert mail["to"] == "admin@lavelondon.com"
    token = re.search(r"/admin#/reset/(\S+)", mail["text"]).group(1)

    assert api.post("/api/staff/auth/reset", json={"token": token, "password": "short"}).status_code == 422
    r = api.post("/api/staff/auth/reset", json={"token": token, "password": "a-fresh-admin-password"})
    assert r.json() == {"ok": True, "email": "admin@lavelondon.com"}
    assert api.post("/api/staff/auth/login", json={"email": "admin@lavelondon.com", "password": "a-fresh-admin-password"}).status_code == 200
    # The link works once.
    again = api.post("/api/staff/auth/reset", json={"token": token, "password": "another-new-password"})
    assert again.status_code == 400 and "expired or has already been used" in again.json()["detail"]
    assert api.post("/api/staff/auth/reset", json={"token": "x" * 40, "password": "another-new-password"}).status_code == 400


def test_co_uk_goes_to_the_main_address(api, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "site_url", "https://lavelondon.com")
    for host in ("lavelondon.co.uk", "www.lavelondon.co.uk"):
        r = api.get("/atelier/prices/?x=1", headers={"host": host}, follow_redirects=False)
        assert r.status_code == 301 and r.headers["location"] == "https://lavelondon.com/atelier/prices/?x=1"


def test_browsers_keep_files(api):
    css = api.get("/static/site/site.css?v=41")
    assert css.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert api.get("/static/site/site.css").headers["cache-control"] == "public, max-age=86400"
    assert api.get("/static/site/fonts/century-gothic-400.woff2").headers["cache-control"] == "public, max-age=2592000"
    assert api.get("/admin").headers["cache-control"] == "no-cache"
    assert "cache-control" not in api.get("/atelier/").headers  # pages are always fresh
    from app.main import cache_rule
    assert cache_rule("/media/202610-0123456789abcdef.webp", False) == "public, max-age=2592000"
    assert cache_rule("/media/thumbs/202610-0123456789abcdef.webp", False) == "public, max-age=2592000"
    assert cache_rule("/media/shirt-1.webp", False) == "public, max-age=86400"


def _photo(width, height, fmt="WEBP"):
    import random
    from io import BytesIO
    from PIL import Image
    random.seed(1)
    img = Image.frombytes("RGB", (width, height), bytes(random.getrandbits(8) for _ in range(width * height * 3)))
    out = BytesIO()
    img.save(out, fmt, quality=100)
    return out.getvalue()


def test_oversized_photos_are_slimmed(tmp_path, monkeypatch):
    from io import BytesIO
    from PIL import Image
    from app.services import media

    big = _photo(2400, 1200)
    small = media.slim(big, ".webp")
    assert Image.open(BytesIO(small)).size == (1920, 960) and len(small) < len(big)
    light = _photo(300, 200, "JPEG")
    assert len(light) < media.SLIM_FROM and media.slim(light, ".jpg") is light  # already light: untouched
    assert media.slim(b"not a photo", ".png") == b"not a photo"

    # The library pass: slims uploads in place (same name), makes small copies, leaves bundled photos, runs once.
    from app.services import storage
    monkeypatch.setattr(storage, "_store", storage.Folder(tmp_path))
    upload = tmp_path / "202610-0123456789abcdef.webp"
    upload.write_bytes(big)
    bundled = tmp_path / "shirt-1.webp"
    bundled.write_bytes(big)
    assert media.slim_library(tmp_path) == 1
    assert Image.open(upload).width == 1920 and bundled.read_bytes() == big
    assert Image.open(tmp_path / "thumbs" / upload.name).width == media.THUMB_WIDTH
    assert media.small_url(f"/media/{upload.name}") == f"/media/thumbs/{upload.name}"
    assert media.small_url("/media/shirt-1.webp") == "/media/shirt-1.webp"
    stamp = upload.stat().st_mtime_ns
    assert media.slim_library(tmp_path) == 0 and upload.stat().st_mtime_ns == stamp


def test_uploads_are_slimmed(api, staff_headers, tmp_path, monkeypatch):
    from PIL import Image
    from app.routers import staff
    from app.services import media
    from app.services import storage
    monkeypatch.setattr(storage, "_store", storage.Folder(tmp_path))
    r = api.post("/api/staff/uploads", headers=staff_headers, files={"file": ("big.webp", _photo(2400, 1200), "image/webp")})
    name = r.json()["url"].removeprefix("/media/")
    assert Image.open(tmp_path / name).width == 1920 and (tmp_path / "thumbs" / name).exists()


def test_brand_lines(api, db_session):
    db = db_session()
    from app.models import PageContent, SiteContent
    from app.services.content import update_brand_wording
    from app.site.defaults import footer

    # Saved before the brand lines: old wording is brought up to date; wording rewritten in /admin is left alone.
    old_footer = footer() | {"values_heading": "Care better.  Preserve what you treasure.",
                             "values_text": "Our values guide every choice: intentional care for **people**, **planet**, "
                                            "and the **textiles** you treasure."}
    db.add(SiteContent(key="footer", value=old_footer))
    principles = db.query(PageContent).filter_by(path="/laveworld/impact/principles/").one()
    principles.intro = "Care better. Preserve what you treasure."
    planet = db.query(PageContent).filter_by(path="/laveworld/impact/planet/").one()
    planet.body = "Our own words about the planet."
    db.commit()

    assert update_brand_wording(db) == 2
    assert update_brand_wording(db) == 0  # nothing left to change
    saved = db.get(SiteContent, "footer").value
    assert saved["values_heading"] == "Care Better. Preserve what you treasure."
    assert saved["values_text"] == "Intentional care for the **people** and **textiles** you love."
    assert principles.intro == "Care Better. Preserve what you treasure." and planet.body == "Our own words about the planet."

    page = api.get("/laveworld/").text
    assert "Care Better. Preserve what you treasure. Intentional care for the people and textiles you love." in page
    assert "Intentional care for the <strong>people</strong> and <strong>textiles</strong> you love." in page
    assert "planet, and the" not in page


def test_health_check_answers_under_every_address(api):
    for host in ("lavelondon.co.uk", "www.lavelondon.co.uk", "www.lavelondon.com", "lave-os.onrender.com"):
        assert api.get("/healthz", headers={"host": host}, follow_redirects=False).status_code == 200


def test_essence_collection_reads_as_two_lines(api, db_session):
    """Saved plan wording from before is split into two lines on deploy, and the page shows both."""
    import json
    from app.models import SiteContent
    from app.services import content
    from app.site import defaults
    saved = defaults.plans()
    essence = saved["plans"][0]["sections"][0]["items"]
    i = next(n for n, x in enumerate(essence) if x["text"] == "Complimentary Saver collection and return")
    essence[i:i + 2] = [{"text": "Saver collection and return included. One-hour windows £4.95.", "soon": False}]
    with db_session() as db:
        row = db.get(SiteContent, "plans") or SiteContent(key="plans")
        row.value = json.loads(json.dumps(saved))
        db.add(row)
        db.commit()
        assert content.update_brand_wording(db) >= 1
        items = [x["text"] for x in db.get(SiteContent, "plans").value["plans"][0]["sections"][0]["items"]]
    assert "Complimentary Saver collection and return" in items and "One-hour collection windows: £4.95" in items
    assert not any("One-hour windows £4.95." in t for t in items)


def test_policy_pages_are_published_and_linked(api):
    index = api.get("/policies/")
    assert index.status_code == 200 and "being updated" not in index.text
    for slug, words in [("terms", "company number 16329170"), ("cancellation", "Consumer Contracts Regulations 2013"),
                        ("garment-care", "Fair Claims Guide"), ("privacy", "[ICO number]"), ("cookies", "lave_client")]:
        r = api.get(f"/policies/{slug}/")
        assert r.status_code == 200 and words in r.text, slug
        assert f'href="/policies/{slug}/"' in index.text
        assert f"/policies/{slug}/" in api.get("/sitemap.xml").text
    assert "<table>" in api.get("/policies/privacy/").text
    assert api.get("/policies/nonsense/").status_code == 404
    home = api.get("/").text
    assert 'href="/policies/privacy/"' in home and "company number 16329170" in home
    assert api.get("/privacy-policy/", follow_redirects=False).headers["location"] == "/policies/privacy/"


def test_policies_are_added_to_a_site_that_already_exists(api, db_session):
    """Live sites were set up before the policies existed: every deploy adds the missing pages, and leaves edits alone."""
    import inspect
    from sqlalchemy import delete, select
    from app import release
    from app.models import PageContent
    from app.services import content
    with db_session() as db:
        db.execute(delete(PageContent).where(PageContent.path.like("/policies/%")))
        db.commit()
        assert api.get("/policies/terms/").status_code == 404
        assert content.load_policies(db) == 6
        db.commit()
        terms = db.scalar(select(PageContent).where(PageContent.path == "/policies/terms/"))
        terms.body = "Our own wording."
        db.commit()
        assert content.load_policies(db) == 0
        db.commit()
    assert "Our own wording." in api.get("/policies/terms/").text
    assert "load_policies(db)" in inspect.getsource(release.release)  # runs on every deploy, not only a new database


def test_bot_probes_are_turned_away_without_the_database(api, monkeypatch):
    """Bots scanning for /.env and WordPress logins get a plain 404 straight away (they once used up every
    database connection at night)."""
    from app.db import get_db
    from app.main import app

    def no_database():
        raise AssertionError("a bot probe reached the database")
        yield  # noqa: unreachable
    monkeypatch.setitem(app.dependency_overrides, get_db, no_database)
    for path in ("/.env", "/.env/", "/.git/config", "/wp-login.php", "/xmlrpc.php", "/wp-admin/", "/backup.sql"):
        r = api.get(path, follow_redirects=False)
        assert r.status_code == 404 and r.text == "Not found", path


def test_real_not_found_pages_and_old_links_still_work(api):
    r = api.get("/nothing-here-at-all/")
    assert r.status_code == 404 and "couldn't find that page" in r.text
    assert api.get("/privacy-policy/", follow_redirects=False).headers["location"] == "/policies/privacy/"


def test_pass_on_shows_its_new_photo_even_on_a_saved_menu(api, db_session):
    import json
    from app.models import SiteContent
    from app.services import content
    from app.site import defaults
    assert "/media/rehome-pass-on-tote.webp" in api.get("/atelier/rehome/").text
    assert api.get("/media/rehome-pass-on-tote.webp").status_code == 200
    # A live site whose menus were saved in the admin before this change.
    menus = json.loads(json.dumps(defaults.menus()))
    for section in menus["sections"]:
        for sub in section["subnav"]:
            for col in sub["columns"]:
                if col["title"] in ("Pass On", "Re-imagine"):
                    col["image"] = content.MENU_PHOTO_CHANGES[0][1]
    with db_session() as db:
        db.merge(SiteContent(key="menus", value=menus))
        db.commit()
        assert content.update_menu_photos(db) == 1
        assert content.update_menu_photos(db) == 0
    page = api.get("/atelier/rehome/").text
    assert "/media/rehome-pass-on-tote.webp" in page
    # A live site already showing the first Pass On photo moves to the tote, and the old photo no longer ships.
    with db_session() as db:
        row = db.get(SiteContent, "menus")
        saved = json.loads(json.dumps(row.value).replace("rehome-pass-on-tote.webp", "rehome-pass-on.webp"))
        row.value = saved
        db.commit()
        assert content.update_menu_photos(db) == 1
    assert "rehome-pass-on.webp" not in api.get("/atelier/rehome/").text
    assert api.get("/media/rehome-pass-on.webp").status_code == 404
    assert "LAVE-Atelier-Preserve-Renew" in api.get("/atelier/preserve/").text  # Re-imagine keeps its photo


def test_lave_living_has_its_own_page_linked_from_the_menu(api, db_session):
    from app.services import content
    with db_session() as db:
        content.load_pages(db)
        db.commit()
        assert content.load_pages(db) == 0  # added once; edits in the admin are kept
    r = api.get("/memberships/living/")
    assert r.status_code == 200
    assert "<h1>LAVE Living</h1>" in r.text and ("What&#39;s on offer" in r.text or "What's on offer" in r.text)
    assert "Hope App" not in r.text and "Health Assured" not in r.text and "Coming soon" in r.text
    # Laid out like LAVEWorld: a photo banner, five offer cards with icons, three plan cards linking to each plan,
    # a photo-and-text panel, then the small print.
    assert 'class="hero"' in r.text and 'class="values cols-5"' in r.text and r.text.count('class="benefit-icon"') == 5
    assert 'class="values cols-3"' in r.text and 'href="/memberships/#essence"' in r.text and "See Éclat" in r.text
    assert 'class="split-feature"' in r.text and "LAVE_Fabricare_Service_Bedroom" in r.text
    assert 'class="small-print"' in r.text and "116 123" in r.text
    assert 'href="/memberships/living/"' in api.get("/memberships/").text
    assert "/memberships/living/" in api.get("/sitemap.xml").text


def test_a_live_lave_living_page_takes_the_new_layout_on_deploy(api, db_session):
    from app.models import PageContent
    from app.services import content
    old = (content.PAGES_DIR / "lave-living.md").read_text().replace("## Support · What's on offer", "## What's on offer") \
        .replace("## Membership · With your membership", "## With your membership")
    old = content._PHOTO.sub("", old).replace("## Privacy · Private, always\n\n\n", "## Private, always\n")
    with db_session() as db:
        content.load_pages(db)
        page = db.scalar(select(PageContent).where(PageContent.path == "/memberships/living/"))
        page.body = old  # as it went live on 1 November
        db.commit()
        assert content.update_brand_wording(db) >= 1 and content.update_brand_wording(db) == 0  # once only
        assert page.body == (content.PAGES_DIR / "lave-living.md").read_text()
    layout = content.landing(page.body)
    assert [(s["eyebrow"], len(s["cards"]), bool(s["photo"])) for s in layout["sections"]] == [
        ("Support", 5, False), ("Membership", 3, False), ("Privacy", 0, True)]
    assert layout["note"].startswith("<p>LAVE Living is provided") and "Coming soon" in layout["intro"]


def test_no_lave_living_provider_is_named_anywhere(api, db_session):
    from app.models import PageContent, SiteContent
    from app.services import content
    from app.site import defaults
    for path in ("/memberships/", "/memberships/living/", "/memberships/benefits/"):
        assert "Hope App" not in api.get(path).text
    assert "LAVE Living (coming soon)" in api.get("/memberships/").text
    with db_session() as db:
        content.load_policies(db)
        db.commit()
        assert "Hope App" not in db.scalar(select(PageContent).where(PageContent.path == "/policies/privacy/")).body
        # A live site with the old wording: saved plans and the privacy page are brought up to date on deploy.
        page = db.scalar(select(PageContent).where(PageContent.path == "/policies/privacy/"))
        hope = next(c for c in content.POLICY_CHANGES if "Hope App" in c[1])
        page.body = page.body.replace(hope[2], hope[1])
        old_plans = json.loads(json.dumps(defaults.plans(), ensure_ascii=False)
                               .replace('{"text": "Full LAVE Living support", "soon": true}',
                                        '{"text": "Full LAVE Living support, delivered by Hope App", "soon": false}')
                               .replace('"LAVE Living (coming soon)"', '"LAVE Living (Hope App)"'))
        db.merge(SiteContent(key="plans", value=old_plans))
        db.commit()
        assert content.update_policies(db) == 1 and content.update_brand_wording(db) >= 1
        assert "Hope App" not in page.body and "*Last updated 1 November 2026.*" in page.body
        assert "Hope App" not in json.dumps(db.get(SiteContent, "plans").value, ensure_ascii=False)
