"""Fine-grained edits applied by the browser runtime."""

import pytest

from rational import App, Button, Input, Page, State, Text, h, js
from tests.browser._support import collect_errors, playwright, serve

pytestmark = pytest.mark.browser


def make_app():
    app = App()

    @app.page("/")
    class Home(Page):
        count = State(0)
        name = State("")
        items = State(["a"])

        def inc(self):
            self.count += 1

        def set_name(self, value: str):
            self.name = value

        def add(self):
            self.items = [*self.items, f"i{len(self.items)}"]

        def render(self):
            return h(
                "main",
                Text(f"Count: {self.count}", id="count"),
                Button("Inc", on_click=self.inc),
                Button("Mark", on_click=js.set_text("marked", "#marker")),
                Text("plain", id="marker"),
                Input("Name", on_input=self.set_name),
                Text(f"Hi {self.name}", id="hi"),
                Button("Add", on_click=self.add),
                h("ul", *[h("li", Text(i)) for i in self.items]),
            )

    return app


def test_edits_keep_focus_and_client_side_changes(browser):
    server, thread, url = serve(make_app())
    try:
        page = browser.new_page()
        errors = collect_errors(page)
        page.goto(url)

        page.get_by_role("button", name="Mark").click()
        page.get_by_role("button", name="Inc").click()
        playwright.expect(page.locator("#count")).to_have_text("Count: 1")
        # The untouched node keeps its client-side change: only the changed text was patched.
        playwright.expect(page.locator("#marker")).to_have_text("marked")

        field = page.get_by_label("Name")
        field.click()
        field.press_sequentially("Ada")
        playwright.expect(page.locator("#hi")).to_have_text("Hi Ada")
        playwright.expect(field).to_be_focused()
        assert field.input_value() == "Ada"

        page.get_by_role("button", name="Add").click()
        playwright.expect(page.locator("li")).to_have_count(2)
        assert errors == []
    finally:
        server.should_exit = True
        thread.join(5)


def rows_app():
    app = App()

    @app.page("/")
    class Home(Page):
        rows = State(factory=lambda: list(range(6)))
        left = State(0)

        def drop(self):
            self.rows = self.rows[1:]

        def leave(self):
            self.left += 1

        def render(self):
            return h(
                "main",
                Button("Drop", on_click=self.drop),
                Text(f"left={self.left}", id="left"),
                h("ul", *[h("li", h("input", name=f"r{i}", on_blur=self.leave), key=i) for i in self.rows]),
            )

    return app


def test_deleting_a_row_does_not_move_the_rows_after_it(browser):
    """Moving an element blurs the field in it, and resets what is scrolled inside it."""
    server, thread, url = serve(rows_app())
    try:
        page = browser.new_page()
        errors = collect_errors(page)
        page.goto(url)
        page.evaluate(
            """() => {
                window.added = 0;
                new MutationObserver((all) => { for (const m of all) window.added += m.addedNodes.length; })
                    .observe(document.querySelector("ul"), { childList: true });
            }"""
        )
        page.locator("[name=r4]").fill("typing")
        page.evaluate("document.querySelector('button').click()")  # the focus stays in the field
        playwright.expect(page.locator("li")).to_have_count(5)
        playwright.expect(page.locator("[name=r4]")).to_be_focused()
        assert page.locator("[name=r4]").input_value() == "typing"
        assert page.evaluate("window.added") == 0
        assert page.locator("#left").inner_text() == "left=0"
        assert errors == []
    finally:
        server.should_exit = True
        thread.join(5)
