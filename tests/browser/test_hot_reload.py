"""Hot reload that keeps state, in a real browser: the app's process is replaced, dev.js sees it and
reloads, and the page comes back with its server state and its client components' state."""

import socket
import threading
import time

import pytest
import uvicorn

from rational import App, Button, ClientComponent, Column, Page, State, Text
from rational.devstate import DEV_STATE_ENV
from tests.browser._support import collect_errors

pytestmark = pytest.mark.browser


class Toggle(ClientComponent):
    on = State(False)

    def flip(self):
        self.on = not self.on

    def render(self):
        return Button("Switch off" if self.on else "Switch on", on_click=self.flip)


def make_app(label="Clicks"):
    app = App(debug=True)

    @app.page("/items/{item_id}")
    class Item(Page):
        item_id: int = 0
        clicks = State(0)

        def add(self):
            self.clicks += 1

        def render(self):
            return Column(Text(f"Item {self.item_id}"), Button(f"{label}: {self.clicks}", on_click=self.add), Toggle())

    return app


def start(app, port):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError("server did not start")
        time.sleep(0.02)
    return server, thread


def stop(server, thread):
    server.should_exit = True
    thread.join(timeout=5)


def test_a_restart_reloads_the_page_with_its_state(browser, tmp_path, monkeypatch):
    monkeypatch.setenv(DEV_STATE_ENV, str(tmp_path / "dev.sqlite3"))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    first = start(make_app(), port)
    page = browser.new_page()
    errors = collect_errors(page)
    page.goto(f"http://127.0.0.1:{port}/items/3")
    page.get_by_role("button", name="Clicks: 0").click()
    page.get_by_role("button", name="Clicks: 1").click()
    page.get_by_role("button", name="Clicks: 2").wait_for()
    page.get_by_role("button", name="Switch on").click()  # a client component's own state
    page.get_by_role("button", name="Switch off").wait_for()
    page.evaluate("() => { window.beforeReload = true; }")

    stop(*first)  # the code changed: the supervisor replaces the process
    second = start(make_app(label="Taps"), port)
    try:
        page.wait_for_function("() => window.beforeReload === undefined", timeout=15000)  # dev.js reloaded it
        page.get_by_role("button", name="Taps: 2").wait_for()  # the new code, with the state of before
        page.get_by_role("button", name="Switch off").wait_for()
        assert "rw_dev_page" not in page.evaluate("() => document.cookie")  # used up
        page.get_by_role("button", name="Taps: 2").click()
        page.get_by_role("button", name="Taps: 3").wait_for()
    finally:
        stop(*second)
    # While the server was down, the live-reload check could not connect: the browser logs that.
    refused = ("ERR_CONNECTION_REFUSED", "NetworkError", "Connection refused")  # Chromium, Firefox, WebKit
    assert [e for e in errors if not any(text in e for text in refused)] == []
    page.close()
