"""Resumable pages: state survives eviction of the in-memory runtime."""

import asyncio
import logging
import time

import pytest

from rational import App, Button, Column, Component, Input, Limits, Page, PersistentSessionStore, State, Text
from rational.resume import UNUSED_TTL
from rational.stores import MemorySessionDriver
from rational.testing import EventFailedError, TestClient

from .test_live_session import handler_of
from .test_push import Raw


def make_app(snapshots=None, **kwargs):
    app = App(page_snapshots=MemorySessionDriver() if snapshots is None else snapshots, **kwargs)
    mounts = []

    class Counter(Component):
        n = State(0)
        label: str = "count"

        def mount(self):
            mounts.append(self.path)

        def inc(self):
            self.n += 1

        def render(self):
            return Column(Text(f"{self.label}={self.n}"), Button("+", on_click=self.inc))

    @app.page("/items/{item}")
    class Items(Page):
        item: int
        total = State(0, scope="page")

        def bump(self):
            self.total += 10

        def render(self):
            return Column(
                Text(f"item {self.item} total={self.total}"),
                Button("bump", on_click=self.bump),
                Counter(),
            )

    return app, mounts


def test_page_resumes_after_its_runtime_is_evicted():
    app, mounts = make_app()
    with TestClient(app) as client:
        view = client.open("/items/7")
        view.click("+")
        view.click("+")
        view.click("bump")
        assert "count=2" in view.html and "total=10" in view.html

        page_id = app.pages.values()[0].id if len(app.pages) else None
        assert page_id is not None
        app.pages.pop(page_id)  # the process forgot the page
        assert app.pages.get(page_id) is None

        view.click("+")
        assert "count=3" in view.html and "total=10" in view.html and "item 7" in view.html
        assert len(mounts) == 2  # mount() ran again for the rebuilt page


def test_workers_can_take_turns_on_one_page():
    """Without sticky routing each event may reach either worker: an outdated copy is rebuilt, not refused."""
    from rational import PersistentSessionStore

    driver = MemorySessionDriver()
    workers = [TestClient(make_app(driver, session_store=PersistentSessionStore(driver))[0]) for _ in range(2)]
    view = workers[0].open("/items/7")
    workers[1].http.cookies.set("rw_sid", workers[0].http.cookies["rw_sid"])
    for turn in range(4):
        view.client = workers[turn % 2]
        assert "error" not in view.click("+")
    assert "count=4" in view.html


def test_a_snapshot_write_loses_to_a_concurrent_one():
    import asyncio

    app, _ = make_app()
    with TestClient(app) as client:
        client.open("/items/1")
        runtime = app.pages.values()[0]
        runtime.revision = 1  # this worker advanced the page from revision 0...
        assert asyncio.run(app.resume.save(runtime, expect_revision=0))
        runtime.revision = 1  # ...and so did another worker, from the same revision
        assert not asyncio.run(app.resume.save(runtime, expect_revision=0))


def test_unknown_page_without_snapshots_is_still_gone():
    app = App()

    @app.page("/")
    class Home(Page):
        n = State(0)

        def inc(self):
            self.n += 1

        def render(self):
            return Button(f"n={self.n}", on_click=self.inc)

    with TestClient(app) as client:
        view = client.open("/")
        app.pages.pop(app.pages.values()[0].id)
        with pytest.raises(EventFailedError, match="410"):
            view.click("n=0")
        assert "n=0" in view.html  # the page is reloaded, the click is lost


def test_snapshot_skips_values_that_are_not_json():
    app, _ = make_app()
    with TestClient(app) as client:
        client.open("/items/1")
        runtime = app.pages.values()[0]
        comp = next(c for c in runtime.components.values() if c.path and c.path.endswith("Counter:0"))
        comp._rw_state["blob"] = {1, 2}
        snap = app.resume.snapshot(runtime)
        assert "blob" not in snap["components"][comp.path]


async def test_persistent_sessions_carry_json_session_state():
    from rational.stores import PersistentSessionStore

    driver = MemorySessionDriver()
    first = PersistentSessionStore(driver)
    session = first.create()
    session.state["k"] = {"a": 1}
    session.state["blob"] = {1, 2}
    session.bump()
    await first.save(session)

    other = PersistentSessionStore(driver)  # another worker
    loaded = await other.load(session.id)
    assert loaded.state == {"k": {"a": 1}}


async def test_serverless_database_uses_a_null_pool():
    from sqlalchemy.pool import NullPool

    from rational.backend.database import Database

    db = Database("sqlite+aiosqlite://", serverless=True)
    assert isinstance(db.engine.pool, NullPool)
    await db.engine.dispose()


def deployed(driver, version):
    """The same page as served by two releases of the app."""
    from rational import PersistentSessionStore

    app = App(page_snapshots=driver, session_store=PersistentSessionStore(driver))

    class Counter(Component):
        if version == "renamed":
            count = State(0)
        elif version == "retyped":
            n = State("")
        else:
            n = State(0)
        if version == "extended":
            note = State("new state is fine")

        def inc(self):
            if version in ("old", "extended"):
                self.n += 1

        def render(self):
            return Button(f"+ {version}", on_click=self.inc)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Counter()

    return TestClient(app)


def ticking_deployment(driver, version, running):
    """A page whose ``mount()`` starts a task, as served by one release of the app."""
    app = App(page_snapshots=driver, session_store=PersistentSessionStore(driver))

    class Ticker(Component):
        def mount(self):
            self.run_task(self.tick)

        async def tick(self):
            running.append(version)
            try:
                await asyncio.Event().wait()
            finally:
                running.remove(version)

        def render(self):
            return Text("ticking")

    class Counter(Component):
        if version == "old":
            n = State(0)
        else:
            count = State(0)  # renamed: the old snapshot no longer fits

        def inc(self):
            if version == "old":
                self.n += 1

        def render(self):
            return Button("+", on_click=self.inc)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Column(Ticker(), Counter())

    return app


async def test_a_page_that_cannot_be_resumed_stops_what_its_mount_started():
    """Otherwise each event sent to it leaves one more task running, for good."""
    driver, running = MemorySessionDriver(), []
    raw = Raw(ticking_deployment(driver, "old", running))
    manifest, html = await raw.open_page()
    assert (await raw.event(manifest, handler_of(html)))[0] == 200  # saves n=1
    raw.app = ticking_deployment(driver, "new", running)  # the next events reach a worker running the new code
    for _ in range(3):
        status, data = await raw.event(manifest, handler_of(html))
        assert status == 410 and data["error"]["code"] == "expired"
    await asyncio.sleep(0.05)
    assert running == ["old"]


@pytest.mark.parametrize("version", ["renamed", "retyped"])
def test_a_deploy_that_changes_saved_state_reloads_the_page(version):
    driver = MemorySessionDriver()
    old, new = deployed(driver, "old"), deployed(driver, version)
    view = old.open("/")
    view.click("+ old")
    new.http.cookies.set("rw_sid", old.http.cookies["rw_sid"])
    view.client = new  # the next event reaches a worker running the new code
    reply = view.click("+ old", check=False)
    assert reply["error"]["code"] == "expired"  # 410: the browser reloads the page afresh


def test_a_deploy_that_only_adds_state_resumes():
    driver = MemorySessionDriver()
    old, new = deployed(driver, "old"), deployed(driver, "extended")
    view = old.open("/")
    view.click("+ old")
    new.http.cookies.set("rw_sid", old.http.cookies["rw_sid"])
    view.client = new
    assert "error" not in view.click("+ old")


async def test_a_failed_save_does_not_read_as_another_worker_having_moved_on():
    app, _mounts = make_app()
    client = TestClient(app)
    view = client.open("/items/1")
    runtime = app.pages.get(view.manifest["page"])
    resumer = app.resume
    await resumer.save(runtime)  # stored at this revision
    runtime.revision += 2  # as after an event whose save failed
    assert await resumer.save(runtime, expect_revision=runtime.revision)
    runtime.revision -= 3
    assert not await resumer.save(runtime, expect_revision=runtime.revision)  # the stored one is really newer


def deployed_page_state(driver, kind):
    app = App(page_snapshots=driver, session_store=PersistentSessionStore(driver))

    @app.page("/")
    class Home(Page):
        total = State(kind(), scope="page")

        def bump(self):
            self.total = kind(1)

        def render(self):
            return Button("+", on_click=self.bump)

    return TestClient(app)


def test_page_state_that_no_longer_fits_the_code_reloads_the_page(caplog):
    driver = MemorySessionDriver()
    old, new = deployed_page_state(driver, int), deployed_page_state(driver, str)
    view = old.open("/")
    view.click("+")
    new.http.cookies.set("rw_sid", old.http.cookies["rw_sid"])
    view.client = new
    with caplog.at_level(logging.INFO, "rational"):
        reply = view.click("+", check=False)
    assert reply["error"]["code"] == "expired"
    record = next(r for r in caplog.records if "cannot be resumed" in r.getMessage())
    assert record.levelno == logging.INFO and record.exc_info is None  # after a deploy, not an error


def test_a_page_that_requires_signing_in_does_not_resume_for_a_signed_out_visitor():
    driver = MemorySessionDriver()
    store = PersistentSessionStore(MemorySessionDriver())
    app = App(page_snapshots=driver, session_store=store)

    @app.page("/login")
    class Login(Page):
        def mount(self):
            self.context.session.login("ada")

        def render(self):
            return Text("in")

    @app.page("/account", auth="required")
    class Account(Page):
        def render(self):
            return Button("Act", on_click=lambda: None)

    client = TestClient(app)
    client.http.get("/login")
    view = client.open("/account")
    page_id = view.manifest["page"]
    app.pages.pop(page_id)  # this worker no longer holds it
    app.sessions.get(client.http.cookies["rw_sid"]).data.clear()
    assert view.click("Act", check=False)["error"]["code"] == "expired"


# -- how long snapshots are kept (review 2026-12-05, leak 2: one for every page load, for a day, never deleted) --


def seconds_left(driver, page_id):
    """How long the stored snapshot of this page still has."""
    expires, _ = driver._items[f"rw:page:{page_id}"]
    return round(expires - time.monotonic(), 6)  # 3600.0000000000005 is an hour


def test_a_snapshot_is_kept_for_an_hour_until_the_page_is_used():
    driver = MemorySessionDriver()
    app, _ = make_app(driver)
    client = TestClient(app)
    client.open("/items/1")  # gives the visitor a session
    view = client.open("/items/2")  # a returning visitor's page: it used to be kept for a day at once
    page_id = view.manifest["page"]
    assert seconds_left(driver, page_id) <= UNUSED_TTL

    view.click("+")
    assert seconds_left(driver, page_id) > UNUSED_TTL  # in use: the full time


async def test_an_open_stream_keeps_the_snapshot_for_the_full_time():
    """A dashboard that only receives pushes is in use too: it must resume after a deploy an hour later."""
    driver = MemorySessionDriver()
    app = App(page_snapshots=driver)

    class Ticker(Component):
        count = State(0)

        async def mount(self):
            self.run_task(self.tick)

        async def tick(self):
            await asyncio.sleep(30)

        def render(self):
            return Text(f"Count: {self.count}")

    @app.page("/")
    class Home(Page):
        def render(self):
            return Ticker()

    raw = Raw(app)
    manifest, _ = await raw.open_page()
    assert seconds_left(driver, manifest["page"]) <= UNUSED_TTL

    stream = raw.stream(manifest)
    await stream.next()
    assert seconds_left(driver, manifest["page"]) > UNUSED_TTL
    await stream.close()
    app.pages.clear()


def test_a_page_view_dropped_by_a_quota_loses_its_snapshot():
    """Else the quotas would bound memory while one visitor filled the store, a snapshot per page load."""
    driver = MemorySessionDriver()
    app, _ = make_app(driver, limits=Limits(pages_per_session=3))
    with TestClient(app) as client:  # one event loop throughout: the deletions run in the background
        views = [client.open(f"/items/{n}") for n in range(40)]
        client.http.portal.call(app.background.join)

        assert len(driver) == 3
        views[-1].click("+")  # the ones still held work
        assert views[0].click("+", check=False)["error"]["code"] == "expired"  # the dropped ones are gone for good


def test_a_page_view_that_only_expired_keeps_its_snapshot():
    driver = MemorySessionDriver()
    app, _ = make_app(driver, limits=Limits(max_pages=2))
    with TestClient(app) as client:
        for n in range(6):
            client.open(f"/items/{n}")  # within the quotas, but the main pool has room for two
        client.http.portal.call(app.background.join)
        assert len(app.pages) == 3 and len(driver) == 6  # a later click brings any of them back


def test_signing_in_or_out_deletes_the_snapshots_of_the_sessions_pages():
    """They name the id the session had, so nothing could resume them: they only kept what was typed."""
    driver = MemorySessionDriver()
    app = App(page_snapshots=driver)

    class SignIn(Component):
        password = State("")

        def type(self, value: str):
            self.password = value

        def sign_in(self):
            self.context.session.login("ada")

        def sign_out(self):
            self.context.session.logout()

        def render(self):
            return Column(
                Input("password", type="password", on_input=self.type),
                Button("Sign in", on_click=self.sign_in),
                Button("Sign out", on_click=self.sign_out),
            )

    @app.page("/")
    class Home(Page):
        def render(self):
            return SignIn()

    client = TestClient(app)
    client.open("/")  # another tab
    view = client.open("/")
    view.input("password", "hunter2")
    assert len(driver) == 2 and b"hunter2" in b"".join(value for _, value in driver._items.values())

    view.click("Sign in")
    assert len(driver) == 0  # neither this page's, with the password, nor the other tab's

    view.input("password", "")  # the page still works, and is saved again under the session's new id
    assert len(driver) == 1
    view.click("Sign out")
    assert len(driver) == 0


def test_state_marked_snapshot_false_is_never_stored():
    driver = MemorySessionDriver()
    app = App(page_snapshots=driver)

    class Card(Component):
        number = State("", snapshot=False)
        holder = State("")
        attempts = State(0, scope="page", snapshot=False)

        def fill(self):
            self.number, self.holder, self.attempts = "4111111111111111", "Ada", self.attempts + 1

        def render(self):
            return Column(Text(f"{self.holder}/{self.number}/{self.attempts}"), Button("Fill", on_click=self.fill))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Card()

    view = TestClient(app).open("/")
    view.click("Fill")
    assert "Ada/4111111111111111/1" in view.text
    stored = b"".join(value for _, value in driver._items.values())
    # The whole number: four digits alone turn up in the random session id now and then.
    assert b"Ada" in stored and b"4111111111111111" not in stored and b"attempts" not in stored

    app.pages.pop(view.manifest["page"])  # another worker takes over: what was left out starts again
    view.click("Fill")
    assert "Ada/4111111111111111/1" in view.text

    with pytest.raises(TypeError, match="session state is kept by the session store"):
        State("", scope="session", snapshot=False)
