"""Declarative client operations (``js.*``) in a real browser."""

import pytest

from rational import App, Button, Page, State, Text, h, js
from rational.client import ClientComponent
from tests.browser._support import collect_errors, playwright, serve

pytestmark = pytest.mark.browser


def make_app():
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return h(
                "main",
                Button("Toggle", on_click=js.toggle("#panel")),
                h("div", Text("Panel"), id="panel", hidden=True),
                Button("Hide", on_click=js.hide("#panel")),
                Button("Rename", on_click=js.set_text("Renamed", "#label")),
                Text("Original", id="label"),
                h("input", id="field", value="typed"),
                Button("Clear", on_click=js.set_value("", "#field")),
                Button("Open", on_click=js.open_dialog("#dlg")),
                h("dialog", Text("Hi"), Button("Close", on_click=js.close_dialog()), id="dlg"),
                Button("Gone", on_click=js.remove("#label")),
            )

    return app


def test_client_ops(browser):
    server, thread, url = serve(make_app())
    try:
        page = browser.new_page()
        errors = collect_errors(page)
        page.goto(url)

        panel = page.locator("#panel")
        playwright.expect(panel).to_be_hidden()
        page.get_by_role("button", name="Toggle").click()
        playwright.expect(panel).to_be_visible()
        page.get_by_role("button", name="Hide").click()
        playwright.expect(panel).to_be_hidden()

        page.get_by_role("button", name="Rename").click()
        playwright.expect(page.locator("#label")).to_have_text("Renamed")

        page.get_by_role("button", name="Clear").click()
        playwright.expect(page.locator("#field")).to_have_value("")

        page.get_by_role("button", name="Open").click()
        playwright.expect(page.locator("#dlg")).to_be_visible()
        page.get_by_role("button", name="Close").click()
        playwright.expect(page.locator("#dlg")).to_be_hidden()

        page.get_by_role("button", name="Gone").click()
        playwright.expect(page.locator("#label")).to_have_count(0)
        assert errors == []
    finally:
        server.should_exit = True
        thread.join(timeout=5)


class Renamer(ClientComponent):
    """Operations with arguments only the browser knows (issue #33): a loop variable, a method's argument."""

    names = State(factory=lambda: ["alpha", "beta"])

    def shout(self, name: str):
        self.run_js(js.set_text(name.upper(), "#loud"))

    def render(self):
        return h(
            "div",
            [h("button", f"Name {name}", on_click=js.set_text(name, "#quiet")) for name in self.names],
            [h("button", f"Shout {name}", on_click=lambda name=name: self.shout(name)) for name in self.names],
            [h("button", f"Speak {tag}", on_click=js.set_locale(tag)) for tag in ("pt", "en")],
        )


def test_client_component_ops_with_runtime_arguments(browser):
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            # The texts are the page's: what a client component draws itself, its next render draws again
            return h("main", Renamer(), h("p", "-", id="quiet"), h("p", "-", id="loud"))

    server, thread, url = serve(app)
    try:
        page = browser.new_page()
        errors = collect_errors(page)
        page.goto(url)

        page.get_by_role("button", name="Name beta").click()
        playwright.expect(page.locator("#quiet")).to_have_text("beta")
        page.get_by_role("button", name="Name alpha").click()
        playwright.expect(page.locator("#quiet")).to_have_text("alpha")
        page.get_by_role("button", name="Shout beta").click()
        playwright.expect(page.locator("#loud")).to_have_text("BETA")

        with page.expect_navigation():  # set_locale stores the language and reloads
            page.get_by_role("button", name="Speak pt").click()
        cookies = {c["name"]: c["value"] for c in page.context.cookies()}
        assert cookies["rw_lang"] == "pt"
        assert errors == []
    finally:
        server.should_exit = True
        thread.join(timeout=5)
