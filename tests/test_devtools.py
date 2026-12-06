"""Devtools in --dev: what the panel learns about a page view from the server."""

import logging

from rational import App, Button, ClientComponent, Column, Component, Page, State, Text
from rational.devtools import preview
from rational.testing import TestClient


class Thing:
    def __repr__(self):
        return "<Thing>"


class Counter(Component):
    label: str = "Count"
    count = State(0)
    unread = State("never read")  # only a handler reads it

    def increment(self):
        self.count += 1

    def peek(self):
        return self.unread

    def render(self):
        return Button(f"{self.label}: {self.count}", on_click=self.increment)


class Toggle(ClientComponent):
    on = State(False)

    def flip(self):
        self.on = not self.on

    def render(self):
        return Button("on" if self.on else "off", on_click=self.flip)


def make_app(*, debug=True):
    app = App(debug=debug, secret_key="k" * 32)

    @app.page("/")
    class Home(Page):
        thing = State(factory=Thing)
        big = State(factory=lambda: list(range(5000)))

        def render(self):
            _ = (self.thing, self.big)
            return Column(Text("Home"), Counter(label="Clicks"), Toggle())

    return app


def inspect(client, page):
    return client.http.get("/_rational/dev/inspect", params={"page": page.manifest["page"]})


def test_the_panel_sees_the_tree_with_props_state_and_handlers():
    client = TestClient(make_app())
    page = client.open("/")
    snap = inspect(client, page).json()
    assert snap["page"] == page.manifest["page"] and snap["path"] == "/"
    by_name = {c["name"]: c for c in snap["components"]}
    home, counter, toggle = by_name["make_app.<locals>.Home"], by_name["Counter"], by_name["Toggle"]
    assert home["parent"] is None and counter["parent"] == home["id"] and toggle["parent"] == home["id"]
    assert counter["props"] == {"label": "Clicks"}
    assert counter["state"] == {"count": 0, "unread": {"repr": "(not read yet)"}}  # looking initializes nothing
    assert counter["handlers"] == ["click: increment"] and not counter["client"]
    assert counter["where"] == "tests/test_devtools.py:15"  # where the class is defined
    assert toggle["client"] and toggle["state"] == {"on": False}
    assert home["state"]["thing"] == {"repr": "<Thing>"}  # not JSON data: its repr
    assert home["state"]["big"]["repr"].startswith("[0, 1, 2")  # too big to send whole
    assert "Counter.increment" in snap["handlers"].values()  # an update names the method it ran
    page.click("Clicks: 0")
    after = {c["name"]: c for c in inspect(client, page).json()["components"]}
    assert after["Counter"]["state"]["count"] == 1


def test_the_panel_has_nothing_to_see_outside_debug_mode_or_for_an_unknown_page():
    client = TestClient(make_app(debug=False))
    page = client.open("/")
    assert inspect(client, page).status_code == 404
    debug = TestClient(make_app())
    assert debug.http.get("/_rational/dev/inspect", params={"page": "nope"}).status_code == 404
    assert debug.http.get("/_rational/dev/inspect").status_code == 404


def test_previews_keep_json_data_and_show_the_rest_as_repr():
    assert preview({"a": [1, "x", None]}) == {"a": [1, "x", None]}
    assert preview(Thing()) == {"repr": "<Thing>"}
    shown = preview("x" * 10_000)["repr"]
    assert len(shown) < 210 and "..." in shown


def test_devtools_looks_stay_out_of_the_request_log():
    from rational.dev import INSPECT_PATH, hide_reload_checks

    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1", "GET", INSPECT_PATH + "?page=x", "1.1", 200), None,
    )  # fmt: skip
    hide_reload_checks()
    assert not logging.getLogger("uvicorn.access").filter(record)
