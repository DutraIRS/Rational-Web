"""A flood of requests must not push out the visitors who are using the site.

Requests without a cookie: review 2026-11-24, #1. Addresses that open session after session: review
2026-12-05, leak 1.
"""

import json
import logging
import types

import pytest

from rational import App, Button, Component, Limits, Page, State, Text
from rational.limits import NEW_VISITOR_TTL, client_network
from rational.session import SessionStore
from rational.stores import MemorySessionDriver, PersistentSessionStore
from rational.testing import TestClient


class Counter(Component):
    count = State(0)

    def increment(self):
        self.count += 1

    def render(self):
        return Button(f"Count: {self.count}", on_click=self.increment)


def counter_app(session_store=None, **limits):
    app = App(limits=Limits(**limits), session_store=session_store)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Counter()

    @app.page("/about")
    class About(Page):
        def render(self):
            return Text("static")

    return app


def anonymous_get(app, path="/"):
    """A request from someone who never sends cookies back."""
    return TestClient(app).http.get(path, headers={"accept": "text/html"})


def test_cookieless_requests_do_not_evict_a_returning_visitor():
    app = counter_app(max_pages=20, max_new_pages=10, new_visitor_pages=None)
    user = TestClient(app).open("/")
    user.click("Count: 0")  # the browser came back with its cookie

    for _ in range(200):  # ten times both pools
        assert anonymous_get(app).status_code == 200

    user.click("Count: 1")
    assert "Count: 2" in user.text


def test_a_returning_visitors_first_page_survives_a_flood_once_the_cookie_comes_back():
    app = counter_app(max_pages=20, max_new_pages=10, new_visitor_pages=None)
    client = TestClient(app)
    client.open("/about")  # no session yet: a static page
    first = client.open("/")  # a first-time visitor's page...
    second = client.open("/")  # ...and a returning one's

    for _ in range(50):
        anonymous_get(app)

    second.click("Count: 0")
    assert "Count: 1" in second.text
    assert first.click("Count: 0", check=False)["error"]["code"] == "expired"  # never used: may go


def test_one_session_cannot_fill_the_main_pool():
    app = counter_app(max_pages=10, pages_per_session=3, new_visitor_pages=None)
    victim = TestClient(app).open("/")
    victim.click("Count: 0")

    flooder = TestClient(app)
    for _ in range(50):  # keeps its cookie: every page after the first is a returning visitor's
        flooder.open("/")

    victim.click("Count: 1")
    assert len(app.pages) <= 1 + 3


def flood(app, address, *, sessions, pages):
    """One address opens ``sessions`` sessions and ``pages`` page views in each, keeping every cookie."""
    for _ in range(sessions):
        client = TestClient(app, address=address)
        for _ in range(pages):
            assert client.open("/").status_code == 200


def test_a_few_addresses_cannot_fill_the_main_pool():
    """Six addresses filled a pool of 5,000 in eight seconds: a session is cheap, and each holds 16 page views."""
    app = counter_app(max_pages=60, max_new_pages=60, pages_per_session=4, pages_per_ip=8, new_visitor_pages=None)
    victim = TestClient(app, address="203.0.113.9").open("/")
    victim.click("Count: 0")

    for n in range(6):
        flood(app, f"198.51.100.{n}", sessions=10, pages=4)  # 240 page views, four times the main pool

    victim.click("Count: 1")
    assert "Count: 2" in victim.text
    assert len(app.pages) <= 1 + 6 * 8


def test_an_address_over_its_quota_loses_the_page_view_it_used_least_recently(caplog):
    app = counter_app(pages_per_ip=3, new_visitor_pages=None)
    first, second, third = (TestClient(app, address="198.51.100.7").open("/") for _ in range(3))
    first.click("Count: 0")  # in use: the second is now the least recently used

    with caplog.at_level(logging.WARNING, logger="rational"):
        TestClient(app, address="198.51.100.7").open("/")

    assert "FORWARDED_ALLOW_IPS" in caplog.text  # that address may be a proxy nobody told the server about
    assert second.click("Count: 0", check=False)["error"]["code"] == "expired"
    first.click("Count: 1")
    third.click("Count: 0")
    assert len(app.pages) == 3


def test_page_views_that_are_gone_no_longer_count_for_their_address():
    app = counter_app(pages_per_ip=3, page_ttl=30, new_visitor_pages=None)
    flood(app, "198.51.100.7", sessions=5, pages=2)
    kept = TestClient(app, address="198.51.100.8").open("/")
    assert len(app.pages) == 4 and set(app.pages._by_address) == {"198.51.100.7", "198.51.100.8"}

    app.pages.pop(kept.manifest["page"])
    assert set(app.pages._by_address) == {"198.51.100.7"}
    app.pages.clear()
    assert app.pages._by_address == {}


def test_an_ipv6_network_counts_as_one_address():
    """One customer has 2**64 addresses in a /64: counted one by one, no limit per address would hold."""
    assert client_network("2001:db8:1:2:aaaa::1") == client_network("2001:db8:1:2::2") == "2001:db8:1:2::/64"
    assert client_network("2001:db8:1:3::1") == "2001:db8:1:3::/64"
    assert client_network("::ffff:203.0.113.9") == client_network("203.0.113.9") == "203.0.113.9"
    assert client_network("testclient") == "testclient" and client_network(None) is None

    app = counter_app(pages_per_ip=2, new_visitor_pages="3/minute")
    for host in ("1", "2", "3"):
        assert TestClient(app, address=f"2001:db8:1:2::{host}").open("/").status_code == 200
    assert len(app.pages) == 2  # the quota of page views...
    assert TestClient(app, address="2001:db8:1:2::4").open("/").status_code == 429  # ...and the rate
    assert TestClient(app, address="2001:db8:1:3::1").open("/").status_code == 200  # another network


@pytest.fixture
def still_clock(monkeypatch):
    """Rate limits count per minute in fixed windows: a test that ran across the start of a minute would see
    its count start again. The limiter's clock stays in the middle of one minute instead."""
    monkeypatch.setattr("rational.bots.time", types.SimpleNamespace(time=lambda: 1_800_000_030.0))


@pytest.mark.usefixtures("still_clock")
def test_new_visitor_pages_are_limited_per_ip_without_a_cookie():
    app = counter_app(new_visitor_pages="3/minute")
    returning = TestClient(app)
    returning.open("/")  # its first page counts: it had no cookie yet

    for _ in range(2):
        assert anonymous_get(app).status_code == 200
    refused = anonymous_get(app)
    assert refused.status_code == 429
    assert "set-cookie" not in refused.headers and "retry-after" in refused.headers

    assert returning.open("/").status_code == 200  # a visitor with a session is not counted
    assert anonymous_get(app, "/about").status_code == 200  # nor are pages that need no session


@pytest.mark.usefixtures("still_clock")
@pytest.mark.parametrize("persistent", [False, True], ids=["memory", "persistent"])
def test_refused_first_time_visitors_get_no_session_either(persistent):
    """Or a flood of refused requests would push out the sessions of first-time visitors who use the site."""
    driver = MemorySessionDriver()
    store = PersistentSessionStore(driver) if persistent else SessionStore(max_new=3)
    app = counter_app(session_store=store, new_visitor_pages="2/minute")
    user = TestClient(app).open("/")  # has not clicked yet: its session waits in the pool for new ones
    assert anonymous_get(app).status_code == 200
    for _ in range(10):
        assert anonymous_get(app).status_code == 429

    assert len(store._new) == 2
    if persistent:
        assert len(driver._items) == 2  # no record written for them either
    user.click("Count: 0")
    assert "Count: 1" in user.text


def test_limits_are_validated():
    with pytest.raises(ValueError):
        Limits(new_visitor_pages="lots")
    with pytest.raises(ValueError):
        Limits(pages_per_session=0)
    with pytest.raises(ValueError):
        Limits(pages_per_ip=0)
    assert Limits(pages_per_ip=None).pages_per_ip is None  # no quota per address


def test_the_event_rate_limit_is_per_session_not_per_page_view():
    app = counter_app(event_burst=3, event_rate=0.001, new_visitor_pages=None)
    client = TestClient(app)
    pages = [client.open("/") for _ in range(3)]
    for page in pages:
        page.click(page.find("Count", "click").text)
    fresh = client.open("/")  # a new page view does not come with a new bucket
    assert fresh.click("Count: 0", check=False)["error"]["code"] == "rate_limited"


async def test_session_store_keeps_new_sessions_apart_until_the_cookie_comes_back():
    store = SessionStore(max_items=2, max_new=2)
    kept = store.create()
    assert await store.load(kept.id) is kept  # the browser came back

    for _ in range(10):
        store.create()

    assert await store.load(kept.id) is kept
    assert len(store._store) == 1 and len(store._new) == 2


async def test_persistent_store_keeps_a_first_time_visitors_record_for_an_hour():
    driver = MemorySessionDriver()
    store = PersistentSessionStore(driver, ttl=24 * 3600)
    session = store.create()
    session["x"] = 1
    await store.save(session)

    def lifetime():
        import time

        expires, raw = driver._items[store._key(session.id)]
        return expires - time.monotonic(), json.loads(raw)

    assert lifetime()[0] <= NEW_VISITOR_TTL

    assert await store.load(session.id) is session  # the cookie came back
    await store.save(session)
    assert lifetime()[0] > NEW_VISITOR_TTL
