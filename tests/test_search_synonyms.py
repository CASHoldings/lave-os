"""Search understands other names for items: the 323 item types from the Atelier item spreadsheet, plus everyday
spellings (repository.SYNONYMS_JSON, WORD_ALIASES)."""
import json

from app.services import repository


def _names(db_session, q):
    with db_session() as db:
        return [s.name for s in repository.search(db, q)]


def test_every_synonym_points_at_a_real_item():
    import csv
    names = {row[1] for row in csv.reader(repository.ITEMS_CSV.read_text().splitlines()[1:])}
    types = json.loads(repository.SYNONYMS_JSON.read_text())
    assert len(types) == 323
    assert all(t["service"] in names for t in types if t["service"])


def test_other_names_find_the_item(db_session):
    assert "Jacket, standard" in _names(db_session, "shacket")
    assert "Shirt, non-member hung" in _names(db_session, "oxford shirt")
    assert "Bath towel" in _names(db_session, "beach towel")
    assert "Jacket, puffa" in _names(db_session, "puffer jacket")
    assert "Coat, puffa" in _names(db_session, "puffer coat")


def test_items_without_a_comparable_price_find_the_quote_item(db_session):
    assert _names(db_session, "cape coat") == [repository.QUOTE_IT]
    assert repository.QUOTE_IT in _names(db_session, "dupatta")


def test_own_name_matches_come_first(db_session):
    found = _names(db_session, "jacket")
    first_other = next(i for i, n in enumerate(found) if "jacket" not in n.lower())
    assert all("jacket" not in n.lower() for n in found[first_other:])


def test_search_page_and_shop_tiles_use_other_names(api):
    page = api.get("/search/?q=shacket").text
    assert "Jacket, standard" in page
    shop = api.get("/atelier/prices/").text
    assert "shacket" in shop and "cape coat" in shop  # in the tiles' data-name, for the instant search
