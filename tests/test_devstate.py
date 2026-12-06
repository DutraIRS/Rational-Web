"""Hot reload that keeps state, in --dev: what outlives the app's process, and the page that comes back."""

import asyncio
import logging
import types

import pytest

from rational import App, Button, Column, Page, State, Text, cli
from rational.devstate import CARRY_COOKIE, DEV_STATE_ENV, DevStateStore, dev_serialize, outlive_reloads
from rational.session import SessionStore
from rational.stores import MemorySessionDriver, PersistentSessionStore
from rational.testing import TestClient


def run(coro):
    return asyncio.run(coro)


def test_the_store_keeps_values_with_expiry_and_compare_and_swap_across_processes(tmp_path, monkeypatch):
    path = str(tmp_path / "dev.sqlite3")
    one, other = DevStateStore(path), DevStateStore(path)  # two processes: the old app and the new one

    async def go():
        await one.set("a", b"1", 60)
        assert await other.get("a") == b"1"
        assert await other.cas("a", b"1", b"2", 60) and not await one.cas("a", b"1", b"3", 60)
        assert await one.get("a") == b"2"
        assert await one.cas("b", None, b"new", 60) and not await other.cas("b", None, b"again", 60)
        await one.delete("a")
        assert await other.get("a") is None
        await one.touch("missing", 60)  # nothing to touch: nothing happens
        now = [1000.0]
        monkeypatch.setattr("rational.devstate.time.time", lambda: now[0])
        await one.set("short", b"x", 5)
        await one.touch("short", 30)
        now[0] += 10
        assert await other.get("short") == b"x"  # touched: still there
        now[0] += 30
        assert await other.get("short") is None  # expired
        await one.close()
        await one.close()  # twice is fine
        with pytest.raises(RuntimeError, match="closed"):
            await one.get("b")
        await other.close()

    run(go())


def test_the_made_up_secret_key_is_the_same_in_every_process(tmp_path):
    path = str(tmp_path / "dev.sqlite3")
    first = DevStateStore(path).secret_key()
    assert len(first) >= 32 and DevStateStore(path).secret_key() == first


def test_session_data_that_json_cannot_hold_is_left_out_instead_of_failing():
    payload = {"n": 1, "csrf": "t", "data": {"user": 7, "cart": object()}, "state": {}}
    assert b'"user":7' in dev_serialize(payload) and b"cart" not in dev_serialize(payload)


def test_only_what_the_app_did_not_configure_moves_to_the_dev_store(tmp_path, monkeypatch):
    monkeypatch.delenv(DEV_STATE_ENV, raising=False)
    mine = SessionStore()
    assert outlive_reloads(None, mine, None, 60) == (None, mine, None)  # not under the supervisor: as it was
    monkeypatch.setenv(DEV_STATE_ENV, str(tmp_path / "dev.sqlite3"))
    key, sessions, snapshots = outlive_reloads(None, None, None, 60)
    assert isinstance(sessions, PersistentSessionStore) and isinstance(snapshots, DevStateStore) and key
    driver = MemorySessionDriver()
    assert outlive_reloads("k" * 32, mine, driver, 60) == ("k" * 32, mine, driver)
    assert App(debug=False).resume is None  # production apps never read it


def make_app(count=State(0)):  # noqa: B008 - the same State object is the point: one class per test
    app = App(title="Shop")

    @app.page("/login")
    class Login(Page):
        def mount(self):
            self.context.session.login(7)

        def render(self):
            return Text("Signed in")

    @app.page("/items/{item_id}")
    class Item(Page):
        item_id: int = 0
        clicks = count

        def add(self):
            self.clicks += 1

        def render(self):
            user = self.context.session.user
            return Column(Text(f"Item {self.item_id} for {user}"), Button(f"Clicks: {self.clicks}", on_click=self.add))

    return app


def restart(old, app):
    """What the browser does after a hot reload: the same cookies, and the page view it showed."""
    client = TestClient(app)
    client.http.cookies.update(old.client.http.cookies)
    client.http.cookies.set(CARRY_COOKIE, old.manifest["page"])
    return client


def test_after_a_restart_the_page_comes_back_with_its_state_and_the_session(tmp_path, monkeypatch):
    monkeypatch.setenv("RATIONAL_DEV", "1")
    monkeypatch.setenv(DEV_STATE_ENV, str(tmp_path / "dev.sqlite3"))
    first = TestClient(make_app())
    first.open("/login")
    before = first.open("/items/3")
    before.click("Clicks: 0")
    before.click("Clicks: 1")
    after_app = make_app()  # the new process, with the changed code
    page = restart(before, after_app).open("/items/3")
    assert "Clicks: 2" in page.text and page.manifest["page"] != before.manifest["page"]
    assert "for 7" in page.text  # still signed in: the session outlived the process
    assert page.click("Clicks: 2")  # and it works on from there
    assert "Clicks: 3" in page.text
    old = run(after_app.resume.driver.get(after_app.resume._key(before.manifest["page"])))
    assert old is None  # the old page view's snapshot is used up

    other = restart(before, make_app()).open("/items/4")  # another page: its own state
    assert "Clicks: 0" in other.text
    fresh = TestClient(make_app()).open("/items/3")  # another visitor, or no carried page: fresh
    assert "Clicks: 0" in fresh.text


def test_state_the_changed_code_no_longer_fits_starts_afresh(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("RATIONAL_DEV", "1")
    monkeypatch.setenv(DEV_STATE_ENV, str(tmp_path / "dev.sqlite3"))
    before = TestClient(make_app()).open("/items/3")
    before.click("Clicks: 0")
    with caplog.at_level(logging.INFO, logger="rational"):
        page = restart(before, make_app(State(""))).open("/items/3")  # clicks is a str now
    assert page.status_code == 200 and "Clicks:" in page.text and "Clicks: 1" not in page.text
    assert "starts afresh" in caplog.text


def test_the_supervisor_gives_its_app_a_state_file_and_deletes_it_at_the_end(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.tempfile, "gettempdir", lambda: str(tmp_path))
    started = []

    def start(command, env):
        started.append(env[DEV_STATE_ENV])
        run(DevStateStore(env[DEV_STATE_ENV]).close())  # the app creates it
        return types.SimpleNamespace()

    def changes(directory):
        yield "app.py"
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_start", start)
    monkeypatch.setattr(cli, "_stop", lambda child: None)
    monkeypatch.setattr(cli, "watch", changes)
    args = types.SimpleNamespace(root_path="", log_level=None)
    cli.supervise(("app", "app", str(tmp_path)), args, "127.0.0.1", 8000)
    assert len(started) == 2 and started[0] == started[1]  # the restarted app reads what the first wrote
    assert started[0].startswith(str(tmp_path)) and list(tmp_path.iterdir()) == []
