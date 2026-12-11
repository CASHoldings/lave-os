"""Customer journey: founding members, referrals, feedback after delivery and check-in emails."""
from datetime import datetime, timedelta

import pytest

from app.auth import issue_client_token
from app.models import (Client, ClientCredit, ClientNudge, Membership, MembershipPlan, MembershipStatus, Order,
                        OrderEvent, OrderFeedback, OrderStatus)
from app.services import accounts, journey, mailer
from tests.conftest import NOW, form_fields


@pytest.fixture(autouse=True)
def _clean():
    accounts.reset_limits()
    mailer.OUTBOX.clear()


def _client(s, email, first="Ada", **kw):
    c = Client(email=email, first_name=first, email_verified_at=NOW, **kw)
    s.add(c)
    s.commit()
    return c


def _member(s, c, plan=MembershipPlan.essence, status=MembershipStatus.active):
    m = Membership(client_id=c.id, plan=plan, status=status)
    s.add(m)
    s.commit()
    return m


def _delivered(s, c, at, ref_status=OrderStatus.delivered):
    o = Order(client_id=c.id, status=ref_status)
    s.add(o)
    s.commit()
    s.add(OrderEvent(order_id=o.id, status="delivered", at=at))
    s.commit()
    return o


# Founding members

def test_founding_numbers_stop_at_the_cap(api, db_session):
    with db_session() as s:
        from app.services.shop import set_setting
        set_setting(s, "founding_cap", "2")
        s.commit()
        ms = [_member(s, _client(s, f"m{i}@example.com")) for i in range(3)]
        assert [journey.make_founding(s, m) for m in ms] == [1, 2, None]
        assert journey.make_founding(s, ms[0]) == 1  # keeps its number
        assert journey.founding_places(s) == {"cap": 2, "taken": 2, "left": 0, "open": False}


def test_membership_page_shows_founding_places(api):
    page = api.get("/memberships/").text
    assert "<strong>100</strong> of 100 founding places left" in page


def test_welcome_email_names_the_founding_number():
    from app.services import notices
    notices.welcome_member(Client(email="f@example.com", first_name="Fi"), "essence", 7)
    text = mailer.last_to("f@example.com")["text"]
    assert "founding member no. 7" in text and "care preferences" in text


# Referrals

def test_invite_link_to_credit_for_both(api, db_session):
    with db_session() as s:
        inviter = _client(s, "inviter@example.com", "Iris")
        code = journey.referral_code(s, inviter)
    r = api.get(f"/r/{code}/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/account/register/")
    assert "Iris invited you" in api.get("/account/register/").text
    api.post("/account/register/", data={"first_name": "Finn", "email": "friend@example.com",
                                         "password": "a-long-password", **form_fields()})
    with db_session() as s:
        friend = s.query(Client).filter_by(email="friend@example.com").one()
        assert friend.referred_by_id == inviter.id
        friend.email_verified_at = NOW
        s.commit()
        assert journey.reward_referrals(s) == 1  # the friend's welcome credit
        assert s.query(ClientCredit).filter_by(client_id=friend.id).one().amount_pence == 1000
        assert "Iris invited you" in mailer.last_to("friend@example.com")["subject"]
        assert journey.reward_referrals(s) == 0  # once only
        s.add(Order(client_id=friend.id, paid_at=NOW))
        s.commit()
        assert journey.reward_referrals(s) == 1  # the inviter, once the first order is paid
        assert s.query(ClientCredit).filter_by(client_id=inviter.id).one().amount_pence == 1500
        assert journey.reward_referrals(s) == 0


def test_no_self_referral_and_unknown_codes_ignored(api, db_session):
    with db_session() as s:
        c = _client(s, "self@example.com")
        code = journey.referral_code(s, c)
        assert not journey.record_referral(s, c, code)
        assert not journey.record_referral(s, c, "NOPE1234")
    r = api.get("/r/NOPE1234/", follow_redirects=False)
    assert "lave_ref" not in r.headers.get("set-cookie", "")


def test_account_page_shows_invite_link(api, db_session):
    with db_session() as s:
        c = _client(s, "acct@example.com", "Ola")
        api.cookies.set("lave_client", issue_client_token(c))
    page = api.get("/account/").text
    assert "Invite a neighbour" in page and "/r/" in page


# Feedback

def test_feedback_asked_once_a_day_after_delivery(api, db_session):
    with db_session() as s:
        c = _client(s, "fb@example.com")
        too_soon = _delivered(s, c, NOW - timedelta(hours=2))
        due = _delivered(s, c, NOW - timedelta(hours=30))
        _delivered(s, c, NOW - timedelta(days=20))  # long ago: never asked
        assert journey.ask_feedback(s, NOW) == 1
        assert journey.ask_feedback(s, NOW) == 0
        fb = s.query(OrderFeedback).one()
        assert fb.order_id == due.id and fb.order_id != too_soon.id
        assert "How did we do?" == mailer.last_to("fb@example.com")["subject"]
        ref, key = due.ref, fb.key
    assert api.get(f"/feedback/{ref}/?key=wrong&score=5").status_code == 404
    page = api.get(f"/feedback/{ref}/?key={key}&score=2").text
    assert "You scored us 2 out of 5" in page
    page = api.post(f"/feedback/{ref}/", data={"key": key, "note": "A button was missing"}).text
    assert "gone straight to our founder" in page
    with db_session() as s:
        fb = s.query(OrderFeedback).one()
        assert fb.score == 2 and fb.note == "A button was missing"


def test_good_score_offers_the_google_review(api, db_session, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "google_review_url", "https://g.page/r/lave/review")
    with db_session() as s:
        c = _client(s, "happy@example.com")
        o = _delivered(s, c, NOW - timedelta(hours=30))
        journey.ask_feedback(s, NOW)
        key = s.query(OrderFeedback).one().key
    assert "Leave a Google review" in api.get(f"/feedback/{o.ref}/?key={key}&score=5").text
    assert "Leave a Google review" not in api.get(f"/feedback/{o.ref}/?key={key}&score=3").text


def test_staff_see_feedback(api, db_session, staff_headers):
    with db_session() as s:
        c = _client(s, "seen@example.com")
        o = _delivered(s, c, NOW - timedelta(hours=30))
        journey.ask_feedback(s, NOW)
        journey.record_feedback(s, s.query(OrderFeedback).one(), score=4, note="Lovely")
    J = api.get("/api/staff/journey", headers=staff_headers).json()
    assert J["feedback"]["average"] == 4 and J["feedback"]["items"][0]["note"] == "Lovely"
    r = api.put("/api/staff/journey/settings", headers=staff_headers, json={"founding_cap": 50})
    assert r.json()["founding_cap"] == 50


# Check-in emails

def test_allowance_nudge_from_the_20th_once_a_month(api, db_session):
    with db_session() as s:
        idle = _member(s, _client(s, "idle@example.com")).client
        busy = _member(s, _client(s, "busy@example.com")).client
        s.add(Order(client_id=busy.id, created_at=datetime(2026, 10, 3)))
        s.commit()
        assert journey.allowance_nudges(s, datetime(2026, 10, 10)) == 0  # too early in the month
        assert journey.allowance_nudges(s, datetime(2026, 10, 21)) == 1
        assert journey.allowance_nudges(s, datetime(2026, 10, 22)) == 0
        text = mailer.last_to("idle@example.com")["text"]
        assert "October" in text and "/emails/off/" in text
        assert mailer.last_to("busy@example.com") is None


def test_upgrade_nudge_for_busy_essence_members(api, db_session):
    with db_session() as s:
        c = _member(s, _client(s, "up@example.com")).client
        for d in (datetime(2026, 8, 3), datetime(2026, 8, 17), datetime(2026, 9, 2), datetime(2026, 9, 20)):
            s.add(Order(client_id=c.id, created_at=d))
        s.commit()
        assert journey.upgrade_nudges(s, datetime(2026, 10, 5)) == 1
        assert "Elevate" in mailer.last_to("up@example.com")["text"]
        assert journey.upgrade_nudges(s, datetime(2026, 11, 5)) == 0  # not again within six months


def test_winback_after_30_days_and_stop_link(api, db_session):
    with db_session() as s:
        c = _client(s, "gone@example.com")
        m = _member(s, c, status=MembershipStatus.cancelled)
        m.updated_at = datetime(2026, 9, 1)
        s.commit()
        assert journey.winback_nudges(s, datetime(2026, 9, 20)) == 0
        assert journey.winback_nudges(s, datetime(2026, 10, 2)) == 1
        assert journey.winback_nudges(s, datetime(2026, 10, 3)) == 0
        url = journey.unsubscribe_url(c).split("localhost:8000", 1)[-1]
        cid = c.id
    assert "no more check-in notes" in api.get(url).text
    with db_session() as s:
        assert s.get(Client, cid).nudges_off
        m = s.query(Membership).filter_by(client_id=cid).one()
        assert journey.winback_nudges(s, datetime(2026, 12, 1)) == 0  # 90-day note not sent once stopped


def test_quiet_pay_as_you_go_clients(api, db_session):
    with db_session() as s:
        c = _client(s, "quiet@example.com")
        s.add(Order(client_id=c.id, created_at=datetime(2026, 8, 1)))
        s.commit()
        assert journey.winback_nudges(s, datetime(2026, 10, 2)) == 1
        assert "Wardrobe" in mailer.last_to("quiet@example.com")["subject"]
        assert journey.winback_nudges(s, datetime(2026, 10, 3)) == 0


def test_atelier_page_explains_how_it_works(api):
    page = api.get("/atelier/").text
    assert "How LAVE works" in page and "Every piece is tagged" in page
    assert "How LAVE works" not in api.get("/").text
