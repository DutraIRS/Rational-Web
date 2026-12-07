"""self.t() in client components: the server's first paint, and the catalogs the page gives the browser."""

import json
import re

import pytest

from rational import App, Button, Column, I18n, Page, State, Text
from rational.client import ClientCompileError, ClientComponent
from rational.context import Context
from rational.testing import TestClient

CATALOGS = {
    "en": {"left.one": "{count} task left", "left.other": "{count} tasks left", "hello": "Hello"},
    "pt": {"left.one": "{count} tarefa restante", "left.other": "{count} tarefas restantes"},
    "de": {"hello": "Hallo"},
}


class Left(ClientComponent):
    count = State(2)

    def add(self):
        self.count += 1

    def render(self):
        return Column(
            Text(self.t("left", count=self.count)),
            Text(self.t("hello")),
            Button(self.t("rw.sortable.move_up", item="Ada"), on_click=self.add),
        )


class Quiet(ClientComponent):
    def render(self):
        return Text("no words")


def page_of(component, **options):
    app = App(i18n=I18n(CATALOGS, **options))

    @app.page("/")
    class Home(Page):
        def render(self):
            return component()

    return app


def bundle(view):
    raw = re.search(r'<script type="application/json" id="rw-manifest">(.*?)</script>', view.html)
    return json.loads(raw.group(1)).get("i18n")


def open_in(app, lang=None):
    client = TestClient(app)
    if lang:
        client.http.cookies.set("rw_lang", lang)
    return client.open("/")


def test_the_first_paint_translates_on_the_server():
    view = open_in(page_of(Left), "pt")
    assert "2 tarefas restantes" in view.text
    assert "Hello" in view.text  # pt has no "hello": the default's
    assert "Move Ada up" in view.text  # a framework key the app did not translate: its English


def test_the_page_gives_the_browser_the_visitors_catalogs():
    found = bundle(open_in(page_of(Left), "pt"))
    assert found["locale"] == "pt" and found["default"] == "en" and found["all"] is False
    assert set(found["catalogs"]) == {"pt", "en"}  # what a lookup in pt can reach; not de
    assert found["catalogs"]["pt"] == CATALOGS["pt"]
    assert found["english"] == {"rw.sortable.move_up": "Move {item} up"}


def test_browser_all_sends_every_catalog():
    found = bundle(open_in(page_of(Left, browser="all"), "pt"))
    assert found["all"] is True and set(found["catalogs"]) == {"en", "pt", "de"}


def test_a_page_whose_client_components_do_not_translate_sends_no_catalogs():
    assert bundle(open_in(page_of(Quiet), "pt")) is None


def test_without_catalogs_framework_keys_still_have_their_english():
    view = open_in(without_catalogs(Left))
    assert "Move Ada up" in view.text and "left" in view.text  # an app key without catalogs is the key
    found = bundle(view)
    assert found["catalogs"] == {} and found["english"] == {"rw.sortable.move_up": "Move {item} up"}


def without_catalogs(component):
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return component()

    return app


def test_context_t_gives_framework_keys_their_english():
    ctx = Context(app=without_catalogs(Quiet))
    assert ctx.t("rw.sortable.move_down", item="row 2") == "Move row 2 down"
    assert ctx.t("unknown.key") == "unknown.key"


class Starred(ClientComponent):
    def render(self):
        params = {"count": 1}
        return Text(self.t("left", **params))


def test_t_takes_the_key_and_named_parameters():
    with pytest.raises(ClientCompileError, match=r"self\.t\(\) takes the key"):
        open_in(page_of(Starred))


def test_browser_must_be_visitor_or_all():
    with pytest.raises(ValueError, match="browser must be"):
        I18n(CATALOGS, browser="some")
