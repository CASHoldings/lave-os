"""The website concierge: tools read LAVE OS, the client confirms every change, chats are kept for the playbook."""
import copy
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models import ConciergeChat
from app.services.concierge import agent, tools
from tests.conftest import wp_token
from tests.test_gaps import _book


class FakeClaude:
    """Plays a script of turns: each is a list of ("text", str) or ("tool", name, input). Records what it was sent."""

    def __init__(self, *turns):
        self.turns, self.sent = list(turns), []
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kw):
        self.sent.append(copy.deepcopy(kw))  # the loop keeps adding to the same list
        turn = self.turns.pop(0)
        content = []
        for i, part in enumerate(turn):
            if part[0] == "text":
                content.append(NS(type="text", text=part[1]))
            else:
                content.append(NS(type="tool_use", id=f"t{len(self.sent)}_{i}", name=part[1], input=part[2]))
        stop = "tool_use" if any(c.type == "tool_use" for c in content) else "end_turn"
        return NS(content=content, stop_reason=stop, usage=NS(input_tokens=100, output_tokens=20))

    def results(self, n):
        """The tool results sent back on the n-th request (0-based)."""
        return [b for b in self.sent[n]["messages"][-1]["content"]]


@pytest.fixture
def claude(monkeypatch):
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "test-key")

    def use(*turns):
        fake = FakeClaude(*turns)
        monkeypatch.setattr(agent, "_client", fake)
        return fake
    return use


def _sign_in(api, wp_id=42, email="client@example.com"):
    token = api.post("/api/auth/wp-exchange", json={"token": wp_token(wp_id=wp_id, email=email)}).json()["token"]
    api.cookies.set("lave_client", token)
    return {"Authorization": f"Bearer {token}"}


def test_off_without_a_key(api):
    assert api.get("/api/concierge/status").json() == {"enabled": False}
    assert api.post("/api/concierge/chat", json={"message": "Hello"}).status_code == 503
    assert 'id="concierge"' not in api.get("/").text


def test_answers_a_price_question_from_the_price_list(api, claude, db_session):
    fake = claude([("tool", "search_prices", {"query": "shirt"})], [("text", "A shirt is £4.50.")])
    assert 'id="concierge"' in api.get("/").text
    r = api.post("/api/concierge/chat", json={"message": "How much is a shirt?"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reply"] == "A shirt is £4.50." and body["actions"] == []
    result = fake.results(1)[0]
    assert result["type"] == "tool_result" and not result["is_error"] and "Shirt" in result["content"]
    # The playbook is in the (cached) system prompt; who's asking goes with the message.
    assert "Quote a price only from search_prices" in fake.sent[0]["system"][0]["text"]
    assert "Not signed in." in fake.sent[0]["messages"][-1]["content"]
    assert fake.sent[0]["model"] == "claude-opus-5-5" and fake.sent[0]["tools"][0]["strict"] is True

    # The same chat carries on with its history, and is kept for staff.
    fake2 = claude([("text", "Of course.")])
    api.post("/api/concierge/chat", json={"message": "And a suit?", "chat": body["chat"]})
    assert [m["content"] for m in fake2.sent[0]["messages"][:2]] == ["How much is a shirt?", "A shirt is £4.50."]
    with db_session() as s:
        c = s.scalar(select(ConciergeChat))
        assert c.turns == 2 and c.transcript[1]["tools"] == ["search_prices"] and c.input_tokens == 300


def test_offers_a_booking_button_and_checks_the_postcode(api, claude):
    fake = claude([("tool", "check_postcode", {"postcode": "sw11 1aa"}), ("tool", "start_booking", {"postcode": "SW11 1AA"})],
                  [("text", "We come to you. Press the button to choose a time.")])
    r = api.post("/api/concierge/chat", json={"message": "Can you collect from SW11 1AA?"}).json()
    assert r["actions"] == [{"type": "link", "label": "Book a collection", "href": "/book/?postcode=SW11+1AA"}]
    results = fake.results(1)
    assert len(results) == 2  # both calls answered in one message


def test_signed_out_visitors_cant_see_orders(api, claude):
    fake = claude([("tool", "my_visits", {})], [("text", "Please sign in.")])
    api.post("/api/concierge/chat", json={"message": "When is my collection?"})
    result = fake.results(1)[0]
    assert result["is_error"] and "/account/login/" in result["content"]


def test_a_client_sees_only_their_own_order_and_confirms_a_cancellation(api, claude, db_session):
    other = _sign_in(api, wp_id=99, email="other@example.com")
    api.patch("/api/me", headers=other, json={"phone": "07700 900999"})
    theirs = _book(api, other)
    h = _sign_in(api)
    api.patch("/api/me", headers=h, json={"phone": "07700 900123"})
    mine = _book(api, h)
    visit = mine["bookings"][0]["id"]

    fake = claude([("tool", "order_status", {"ref": theirs["ref"]}), ("tool", "order_status", {"ref": mine["ref"].lower()})],
                  [("tool", "offer_cancel_visit", {"booking_id": theirs["bookings"][0]["id"]}),
                   ("tool", "offer_cancel_visit", {"booking_id": visit, "reason": "Away that day"})],
                  [("text", "Press the button to cancel.")])
    r = api.post("/api/concierge/chat", json={"message": "Cancel my collection please"}).json()
    first, second = fake.results(1)
    assert first["is_error"] and "No order with that reference" in first["content"]
    assert not second["is_error"] and mine["ref"] in second["content"]
    assert fake.results(2)[0]["is_error"]  # someone else's visit
    assert "Signed in: Celia" not in fake.sent[0]["messages"][-1]["content"]  # this client has no name; no one else's
    (action,) = r["actions"]
    assert action["type"] == "confirm" and action["url"] == f"/api/me/bookings/{visit}/cancel"

    # Nothing has changed until the client presses the button, which calls the ordinary endpoint.
    assert api.get("/api/me/bookings", headers=h).json()[0]["status"] == "scheduled"
    pressed = api.post(action["url"], headers=h, json=action["body"])
    assert pressed.status_code == 200 and pressed.json()["status"] == "cancelled"


def test_moving_a_visit_only_offers_free_windows(api, claude):
    h = _sign_in(api)
    api.patch("/api/me", headers=h, json={"phone": "07700 900123"})
    visit = _book(api, h)["bookings"][0]
    free = api.get("/api/slots?start=2026-10-08&days=1&window=saver").json()[0]
    fake = claude([("tool", "offer_move_visit", {"booking_id": visit["id"], "day": "2026-10-08", "template_id": 999999}),
                   ("tool", "offer_move_visit", {"booking_id": visit["id"], "day": free["day"], "template_id": free["template_id"]})],
                  [("text", "Here you are.")])
    r = api.post("/api/concierge/chat", json={"message": "Move it to Thursday"}).json()
    bad, good = fake.results(1)
    assert bad["is_error"] and not good["is_error"]
    assert r["actions"][0]["body"] == {"template_id": free["template_id"], "day": "2026-10-08"}
    assert api.post(r["actions"][0]["url"], headers=h, json=r["actions"][0]["body"]).status_code == 200


def test_a_chat_stays_with_its_client(api, claude, db_session):
    _sign_in(api)
    claude([("text", "Hello.")])
    token = api.post("/api/concierge/chat", json={"message": "Hi"}).json()["chat"]
    _sign_in(api, wp_id=99, email="other@example.com")
    claude([("text", "Hello again.")])
    assert api.post("/api/concierge/chat", json={"message": "Hi", "chat": token}).json()["chat"] != token
    assert api.post("/api/concierge/feedback", json={"chat": token, "rating": -1}).status_code == 404


def test_feedback_reaches_staff_and_the_morning_email(api, claude, staff_headers, db_session):
    claude([("text", "I'm not sure.")])
    token = api.post("/api/concierge/chat", json={"message": "Do you clean wedding dresses?"}).json()["chat"]
    assert api.post("/api/concierge/feedback", json={"chat": token, "rating": -1, "note": "Didn't answer"}).status_code == 200

    o = api.get("/api/staff/concierge?rating=-1", headers=staff_headers).json()
    (row,) = o["chats"]
    assert row["feedback"] == "Didn't answer" and row["first_message"] == "Do you clean wedding dresses?"
    chat = api.get(f"/api/staff/concierge/chats/{row['id']}", headers=staff_headers).json()
    assert chat["transcript"][1]["text"] == "I'm not sure."

    from app.services import digest
    notes = []
    digest._local.items = notes
    try:
        with db_session() as s:
            agent.daily(s)
    finally:
        digest._local.items = None
    assert notes and notes[0]["section"] == "Concierge" and "Didn't answer" in notes[0]["detail"]

    # A lesson goes in the playbook, and from then on in every chat.
    r = api.put("/api/staff/concierge/playbook", headers=staff_headers, json={"text": "- Wedding dresses: yes, by quote."})
    assert r.status_code == 200
    fake = claude([("text", "Yes, by quote.")])
    api.post("/api/concierge/chat", json={"message": "Wedding dress?"})
    assert "Wedding dresses: yes, by quote." in fake.sent[0]["system"][0]["text"]
    api.post(f"/api/staff/concierge/chats/{row['id']}/reviewed", headers=staff_headers)
    assert api.get("/api/staff/concierge?rating=-1", headers=staff_headers).json()["chats"][0]["reviewed"] is True


def test_too_many_tool_calls_hand_over_to_the_atelier(api, claude):
    claude(*[[("tool", "delivery_terms", {})]] * (agent.MAX_TOOL_ROUNDS + 1))
    r = api.post("/api/concierge/chat", json={"message": "Tell me everything"}).json()
    assert "hello@lavelondon.com" in r["reply"]


def test_every_tool_runs_against_the_real_services(api, db_session):
    with db_session() as s:
        ctx = tools.Context(db=s, client=None)
        for name, args in [("check_postcode", {"postcode": "SW11 1AA"}), ("search_prices", {"query": "coats"}),
                           ("delivery_terms", {}), ("membership_plans", {}), ("available_slots", {"window": "hour"}),
                           ("read_policy", {"name": "cancellation"}), ("upcoming_events", {})]:
            out, err = tools.run(ctx, name, args)
            assert not err, (name, out)
        assert tools.run(ctx, "check_postcode", {"postcode": "SW11 1AA"})[0]["in_area"] is True
        assert tools.run(ctx, "search_prices", {"query": "coats"})[0]["results"]
        assert "2 hours" in tools.run(ctx, "read_policy", {"name": "cancellation"})[0]["text"]
        assert tools.run(ctx, "available_slots", {"window": "weekly"})[1] is True
        assert tools.run(ctx, "nope", {})[1] is True
