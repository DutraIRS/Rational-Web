"""The browser runtime's own notices, in the visitor's language when the app translated them."""

import pytest

from rational import App, Button, Column, Component, Forbidden, I18n, Page, State, Text
from tests.browser._support import serve

pytestmark = pytest.mark.browser


class Counter(Component):
    n = State(0)

    def inc(self):
        self.n += 1

    def refuse(self):
        raise Forbidden

    def render(self):
        return Column(
            Text(f"n={self.n}", id="n"), Button("Inc", on_click=self.inc), Button("Refuse", on_click=self.refuse)
        )


def make_app(**options):
    app = App(**options)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Counter()

    return app


TRANSLATED = I18n(
    {
        "en": {},
        "pt": {
            "rw.browser.offline": "Sem conexão com o servidor",
            "rw.browser.bad_response": "Resposta inesperada",
            "rw.error.forbidden": "Não permitido",
        },
    }
)

LISTEN = """() => {
    window.heard = {};
    for (const type of ["rw:offline", "rw:error"]) {
        document.addEventListener(type, (e) => { window.heard[type] = e.detail; });
    }
}"""


def notices(browser, app, locale, break_with):
    server, thread, url = serve(app)
    try:
        context = browser.new_context(locale=locale)
        page = context.new_page()
        page.goto(url)
        page.evaluate(LISTEN)
        if break_with is not None:
            page.route("**/_rational/event", break_with)
        page.get_by_role("button", name="Refuse" if break_with is None else "Inc").click()
        page.wait_for_function("Object.keys(window.heard).length > 0")
        heard = page.evaluate("window.heard")
        context.close()
        return heard
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_a_lost_connection_says_so_in_the_visitors_language(browser):
    heard = notices(browser, make_app(i18n=TRANSLATED), "pt-BR", lambda route: route.abort())
    assert heard["rw:offline"]["message"] == "Sem conexão com o servidor"


def test_a_reply_that_is_not_json_is_reported_in_the_visitors_language(browser):
    heard = notices(
        browser, make_app(i18n=TRANSLATED), "pt-BR", lambda route: route.fulfill(status=200, body="<html>proxy</html>")
    )
    assert heard["rw:error"]["code"] == "bad_response" and heard["rw:error"]["message"] == "Resposta inesperada"


def test_a_refusal_from_a_handler_arrives_translated(browser):
    heard = notices(browser, make_app(i18n=TRANSLATED), "pt-BR", None)
    assert heard["rw:error"]["code"] == "forbidden" and heard["rw:error"]["message"] == "Não permitido"


def test_without_translations_the_notices_are_english(browser):
    app = make_app()
    heard = notices(browser, app, "pt-BR", lambda route: route.abort())
    assert heard["rw:offline"]["message"] == "Could not reach the server"
    heard = notices(browser, app, "pt-BR", lambda route: route.fulfill(status=200, body="nope"))
    assert heard["rw:error"]["message"] == "Unexpected response"
    assert notices(browser, app, "pt-BR", None)["rw:error"]["message"] == "Not allowed"
