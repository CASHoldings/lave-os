def test_pages_render(api):
    for path in ["/", "/atelier/", "/apothecary/", "/memberships/", "/laveworld/", "/atelier/clean/",
                 "/atelier/preserve/adjustments/", "/atelier/clean/women/", "/apothecary/wash/detergents/",
                 "/laveworld/knowledge/thread-by-lave/", "/book/", "/account/"]:
        r = api.get(path)
        assert r.status_code == 200, (path, r.status_code)
    assert api.get("/atelier/nonsense/").status_code == 404
    assert api.get("/nowhere/").status_code == 404
    page = api.get("/atelier/").text
    assert "Welcome to LAVE Atelier" in page and "Fix &amp; Restore" in page
    assert "Maison" not in api.get("/memberships/").text


def test_waitlist(api, db_session):
    from app.models import WaitlistEntry
    r = api.post("/waitlist/", data={"first_name": "Ada", "email": "Ada@Example.com", "source": "Instagram"}, follow_redirects=False)
    assert r.status_code == 303 and "joined" in r.headers["location"]
    api.post("/waitlist/", data={"first_name": "Ada", "email": "ada@example.com"})
    bad = api.post("/waitlist/", data={"first_name": "", "email": "nope"}, follow_redirects=False)
    assert "error" in bad.headers["location"]
    with db_session() as s:
        assert [e.email for e in s.query(WaitlistEntry)] == ["ada@example.com"]
    assert "on the list" in api.get("/apothecary/?waitlist=joined").text


def test_catalogue_pages(api):
    # Each collection is category cards (the Shop services layout), each opening a short page of tiles.
    women = api.get("/atelier/clean/women/").text
    assert 'href="/atelier/clean/women/dresses/"' in women and "Duvets" not in women and 'class="price-row' not in women
    dresses = api.get("/atelier/clean/women/dresses/").text
    assert "Dress, plain short" in dresses and "£23.99" in dresses and "5 for £119.95" in dresses and 'class="shop-tile"' in dresses
    assert api.get("/atelier/clean/women/duvets-and-pillows/").status_code == 404
    assert api.get("/atelier/clean/nobody/dresses/").status_code == 404
    assert "Child&#39;s item, age 0-3" in api.get("/atelier/clean/children/children-s/").text
    assert "Dog blanket" in api.get("/atelier/clean/pets/pets/").text
    assert "Duvet cover, double" in api.get("/atelier/clean/bedding/bed-linen/").text
    assert "Curtains, lined (per m²)" in api.get("/atelier/clean/drapery/curtains-and-blinds/").text
    # Old service pages point at the item that replaced them on the price list.
    r = api.get("/atelier/services/silk-chiffon-dress-dry-cleaning/", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/atelier/prices/dresses/#dress-short-silk"
    assert api.get("/atelier/services/no-such-thing/").status_code == 404
    assert "services" in api.get("/atelier/").text


def test_search(api):
    r = api.get("/search/", params={"q": "cashmere"})
    assert r.status_code == 200 and "Coat, cashmere" in r.text and "/atelier/prices/coats/#coat-cashmere" in r.text and 'class="shop-tile"' in r.text
    assert "Bedding" in api.get("/search/", params={"q": "bedding"}).text
    assert "Nothing matches" in api.get("/search/", params={"q": "zzzz"}).text


def test_membership_page(api):
    page = api.get("/memberships/").text
    for text in ["Care, on a schedule you can count on.", "Everything in Essence, plus:", "Everything in Elevate, plus:",
                 "£290", "£1,290", "LAVE Family", "Coming soon", "At a glance", "Not included", "£16 per additional bag"]:
        assert text in page, text
    for text in ["Your wardrobe, looked after", "Our recommendation", "Your wardrobe, looked after every week", "A month with LAVE",
                 "Beyond the wardrobe", "Now on", "The LAVE promise", "Where does LAVE collect?", "Care for the larger household",
                 "Join as a founding member", "Everything in Elevate"]:
        assert text in page, text
    assert 'class="m-tier featured" id="elevate"' in page
    assert api.get("/memberships/plans/1-290-a-year/", follow_redirects=False).headers["location"] == "/memberships/#eclat"
    assert api.get("/memberships/benefits/lave-run-club/", follow_redirects=False).headers["location"] == "/memberships/#compare"
    cfg = api.get("/api/config").json()["plans"]
    assert [p["annual_pence"] for p in cfg] == [29000, 65000, 129000]


def test_membership_page_saved_before_new_sections_still_shows_them(api, db_session, staff_headers):
    """A page saved in /admin before fields were added keeps its wording and gains the new parts from the defaults."""
    from app.models import SiteContent
    with db_session() as db:
        db.merge(SiteContent(key="page.membership", value={
            "eyebrow": "LAVE Membership", "heading": "Saved heading", "text": "Saved text.",
            "prive_text": "Saved Privé text.", "experiences_text": "Saved experiences text."}))
        db.commit()
    page = api.get("/memberships/").text
    assert "Saved heading" in page and "Saved Privé text." in page and "A month with LAVE" in page
    doc = api.get("/api/staff/content/page.membership", headers=staff_headers).json()["value"]
    doc["heading"] = "Edited again"
    assert api.put("/api/staff/content/page.membership", headers=staff_headers, json={"value": doc}).status_code == 200
    assert "Edited again" in api.get("/memberships/").text
