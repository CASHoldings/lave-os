"""Fixes from the live check of lavelondon.com on 9 December 2026: HEAD requests, security headers, one-hop slash
redirects, old Yoast sitemaps, the API description, and finished events in the sitemap."""
from app.main import security_headers
from tests.test_event_page import _event


def test_head_works_wherever_get_does(api):
    for path in ("/", "/sitemap.xml", "/robots.txt", "/healthz", "/contact/"):
        r = api.head(path)
        assert r.status_code == 200, path
        assert r.content == b""
    assert api.head("/no-such-page/").status_code == 404


def test_security_headers_on_pages_and_admin(api):
    for path in ("/", "/admin"):
        h = api.get(path).headers
        assert h["x-frame-options"] == "SAMEORIGIN"
        assert h["x-content-type-options"] == "nosniff"
        assert "max-age" in h["strict-transport-security"]
        assert h["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "x-frame-options" not in security_headers("/embed/lave.js")


def test_missing_slash_is_one_permanent_redirect(api):
    r = api.get("/atelier?x=1", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/atelier/?x=1"
    # An old WordPress address goes straight to its new home, not via the slashed address.
    r = api.get("/about-lave", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/laveworld/story/"


def test_old_yoast_sitemaps_point_to_the_sitemap(api):
    for path in ("/sitemap_index.xml", "/page-sitemap.xml", "/product-sitemap.xml"):
        r = api.get(path, follow_redirects=False)
        assert r.status_code == 301 and r.headers["location"] == "/sitemap.xml", path
    assert api.get("/sitemap.xml").status_code == 200


def test_api_description_not_published_outside_development(api):
    assert api.get("/openapi.json").status_code == 404


def test_finished_events_stay_out_of_the_sitemap(api, staff_headers):
    _event(api, staff_headers, title="Long Gone", event_starts_at="2026-09-01T18:30", event_ends_at="2026-09-01T20:00")
    _event(api, staff_headers, title="Coming Up")
    sitemap = api.get("/sitemap.xml").text
    assert "/upcoming-events/coming-up/" in sitemap
    assert "long-gone" not in sitemap
    page = api.get("/memberships/access/upcoming-events/long-gone/").text
    assert "noindex" in page and "If your plans change" not in page
