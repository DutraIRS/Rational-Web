"""The browser drops the style rules a page no longer uses when the server starts its style sheet again."""

import pytest

from rational import App, Button, Column, Limits, Page, State, Style, Text
from tests.browser._support import collect_errors, playwright, serve

pytestmark = pytest.mark.browser

RULES = "document.getElementById('rw-styles').sheet.cssRules.length"


def make_app():
    app = App(limits=Limits(event_burst=1000))

    @app.page("/")
    class Home(Page):
        width = State(0)

        def grow(self):
            self.width += 1

        def render(self):
            return Column(
                Text(f"Bar {self.width}", id="bar", style=Style(width=f"{100 + self.width}px", display="block")),
                Button("Grow", on_click=self.grow, style=Style(margin="7px")),
            )

    return app


def test_rules_of_styles_no_longer_used_are_dropped_and_the_page_stays_styled(browser, monkeypatch):
    monkeypatch.setattr("rational.runtime.MAX_PAGE_STYLES", 10)
    server, thread, url = serve(make_app())
    try:
        page = browser.new_page()
        errors = collect_errors(page)
        page.goto(url)
        at_start = page.evaluate(RULES)

        most = at_start
        for click in range(1, 41):
            page.get_by_role("button", name="Grow").click()
            playwright.expect(page.locator("#bar")).to_have_text(f"Bar {click}")
            most = max(most, page.evaluate(RULES))

        # One rule per width ever shown would be 40 more than at the start.
        assert most <= at_start + 12
        assert page.evaluate(RULES) <= at_start + 12
        assert page.locator("#bar").evaluate("el => getComputedStyle(el).width") == "140px"
        assert page.get_by_role("button", name="Grow").evaluate("el => getComputedStyle(el).marginTop") == "7px"
        assert errors == []
    finally:
        server.should_exit = True
        thread.join(timeout=5)
