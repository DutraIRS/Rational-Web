"""self.t() in client components, in a real browser: the same words as the server, plural forms and formats
included, and with I18n(browser="all") a static export that speaks the visitor's language."""

import asyncio
import functools
import http.server
import threading

import pytest

from rational import App, Button, Column, I18n, Page, State, Text
from rational.client import ClientComponent
from rational.export import export_site
from tests.browser._support import collect_errors, playwright, serve

pytestmark = pytest.mark.browser

CATALOGS = {
    "en": {
        "left.one": "{count} task left",
        "left.other": "{count} tasks left",
        "files.zero": "no files",
        "files.one": "one file",
        "files.other": "{count} files",
        "place.one": "{ordinal}st",
        "place.two": "{ordinal}nd",
        "place.few": "{ordinal}rd",
        "place.other": "{ordinal}th",
        "total": "{n:number} people, {share:percent} done, {{braces}}, {missing}",
        "hello": "Hello",
    },
    "pt": {"left.one": "{count} tarefa restante", "left.other": "{count} tarefas restantes", "hello": "Olá"},
    "ru": {
        "left.one": "{count} задача",
        "left.few": "{count} задачи",
        "left.many": "{count} задач",
        "left.other": "{count} задачи",
    },
}


class Words(ClientComponent):
    count = State(0)

    def add(self):
        self.count += 1

    def render(self):
        n = self.count
        return Column(
            Text(self.t("left", count=n), id="left"),
            Text(self.t("files", count=n), id="files"),
            Text(self.t("place", ordinal=n + 1), id="place"),
            Text(self.t("total", n=1234.5 * (n + 1), share=0.25), id="total"),
            Text(self.t("hello"), id="hello"),
            Text(self.t("rw.sortable.move_up", item=f"row {n}"), id="framework"),
            Button("More", on_click=self.add),
        )


def make_app(**options):
    app = App(i18n=I18n(CATALOGS, **options))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Words()

    return app


def export(app, folder):
    """Export in a thread of its own: Playwright's sync API keeps an event loop running in this one."""
    worker = threading.Thread(target=lambda: asyncio.run(export_site(app, folder)))
    worker.start()
    worker.join()
    assert (folder / "index.html").exists()


KEYS = ("left", "files", "place", "total", "hello", "framework")


def texts(page):
    return {key: page.locator(f"#{key}").inner_text() for key in KEYS}


@pytest.mark.parametrize("lang", ["en", "pt", "ru"])
def test_the_browser_translates_as_the_server_does(browser, lang):
    """Each count the browser renders matches what the server renders for the same count."""
    app = make_app()
    server, thread, url = serve(app)
    try:
        context = browser.new_context()
        context.add_cookies([{"name": "rw_lang", "value": lang, "url": url}])
        page = context.new_page()
        errors = collect_errors(page)
        seen = []
        page.goto(url)
        page.wait_for_function("document.querySelector('rw-island').__rw")
        for _ in range(6):
            seen.append(texts(page))
            page.get_by_role("button", name="More").click()
            playwright.expect(page.locator("#place")).not_to_have_text(seen[-1]["place"])
        context.close()
        assert not errors, errors
    finally:
        server.should_exit = True
        thread.join(timeout=5)

    from rational.context import Context

    ctx = Context(app=app)
    ctx._locale = lang
    for n, browser_texts in enumerate(seen):
        assert browser_texts == {
            "left": ctx.t("left", count=n),
            "files": ctx.t("files", count=n),
            "place": ctx.t("place", ordinal=n + 1),
            "total": ctx.t("total", n=1234.5 * (n + 1), share=0.25),
            "hello": ctx.t("hello"),
            "framework": ctx.t("rw.sortable.move_up", item=f"row {n}"),
        }, n


def test_a_static_export_with_every_catalog_speaks_the_visitors_language(browser, tmp_path):
    export(make_app(browser="all"), tmp_path)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    try:
        # The browser's own language, as no server could negotiate it
        context = browser.new_context(locale="pt-BR")
        page = context.new_page()
        page.goto(url)
        playwright.expect(page.locator("#left")).to_have_text("0 tarefa restante")  # CLDR: 0 is "one" in pt
        playwright.expect(page.locator("#hello")).to_have_text("Olá")
        context.close()
        # The language the visitor chose (js.set_locale's cookie) wins over the browser's
        context = browser.new_context(locale="pt-BR")
        context.add_cookies([{"name": "rw_lang", "value": "ru", "url": url}])
        page = context.new_page()
        page.goto(url)
        playwright.expect(page.locator("#left")).to_have_text("0 задач")
        context.close()
        # A language with no catalog: the default
        context = browser.new_context(locale="ja-JP")
        page = context.new_page()
        page.goto(url)
        playwright.expect(page.locator("#hello")).to_have_text("Hello")
        context.close()
    finally:
        httpd.shutdown()


def test_without_browser_all_the_export_keeps_the_default_language(browser, tmp_path):
    export(make_app(), tmp_path)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        context = browser.new_context(locale="pt-BR")
        page = context.new_page()
        page.goto(f"http://127.0.0.1:{httpd.server_address[1]}/")
        page.wait_for_function("document.querySelector('rw-island').__rw")
        playwright.expect(page.locator("#hello")).to_have_text("Hello")
        context.close()
    finally:
        httpd.shutdown()
