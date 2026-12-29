"""The browser runtime's own notices, in the visitor's language when the app translated them."""

import pytest

from rational import App, Button, Column, Combobox, Component, Forbidden, I18n, Page, State, Text
from tests.browser._support import playwright, serve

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


def test_a_combobox_counts_its_options_in_the_plural_forms_of_the_language(browser):
    polish = {
        "rw.browser.no_results": "Brak wyników",
        "rw.browser.results.one": "{count} wynik",
        "rw.browser.results.few": "{count} wyniki",
        "rw.browser.results.many": "{count} wyników",
        "rw.browser.more_results": "Tylko pierwsze {count}",
    }
    app = App(i18n=I18n({"en": {}, "pl": polish}))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Column(
                Combobox("Near", ["a", "ab", "abc", "abcd", "abcde", "x"]),
                Combobox("Far", ["a", "b", "c"], max_options=2, on_search=lambda text: None),
            )

    server, thread, url = serve(app)
    try:
        for locale, told in {
            "pl-PL": ["5 wyników", "3 wyniki", "1 wynik", "Brak wyników", "2 wyniki. Tylko pierwsze 2"],
            "en-US": [
                "5 results available",
                "3 results available",
                "1 result available",
                "No results",
                "2 results available. Showing the first 2; keep typing to narrow them",
            ],
        }.items():
            context = browser.new_context(locale=locale)
            page = context.new_page()
            page.goto(url)
            near, far = page.get_by_role("combobox", name="Near"), page.get_by_role("combobox", name="Far")
            typed = [(near, "a"), (near, "abc"), (near, "abcde"), (near, "zz"), (far, "a")]
            for (box, text), status in zip(typed, told, strict=True):
                box.fill(text)
                playwright.expect(page.get_by_role("status").filter(has_text=status)).to_have_count(1)
            context.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
