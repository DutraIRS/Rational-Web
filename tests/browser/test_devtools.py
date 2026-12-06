"""The devtools panel in --dev, in a real browser: the component tree with its state, and each update."""

import pytest

from rational import App, Button, ClientComponent, Column, Component, Page, State, Text
from tests.browser._support import collect_errors, serve

pytestmark = pytest.mark.browser


class Counter(Component):
    label: str = "Count"
    count = State(0)

    def increment(self):
        self.count += 1

    def render(self):
        return Button(f"{self.label}: {self.count}", on_click=self.increment)


class Toggle(ClientComponent):
    on = State(False)

    def flip(self):
        self.on = not self.on

    def render(self):
        return Button("Switch on" if not self.on else "Switch off", on_click=self.flip)


@pytest.fixture(scope="module")
def site():
    app = App(debug=True, csp=True, secret_key="k" * 32)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Column(Text("Home"), Counter(label="Clicks"), Toggle())

    server, thread, url = serve(app)
    yield url
    server.should_exit = True
    thread.join(timeout=5)


def test_the_panel_shows_components_state_and_updates(browser, site):
    page = browser.new_page()
    errors = collect_errors(page)
    page.goto(site)
    toggle = page.get_by_role("button", name="Rational")
    toggle.click()
    panel = page.get_by_role("complementary", name="Rational devtools")
    panel.get_by_text("count = 0").wait_for()
    assert toggle.get_attribute("aria-expanded") == "true"
    assert "tests/browser/test_devtools.py:11" in panel.inner_text()  # where Counter is defined
    assert 'label = "Clicks"' in panel.inner_text() and "click: increment" in panel.inner_text()

    page.get_by_role("button", name="Clicks: 0").click()
    panel.get_by_text("count = 1").wait_for()  # the server's state, looked at again after the update

    page.get_by_role("button", name="Switch on").click()  # a client component: no request at all
    panel.get_by_text("on = true").wait_for()  # its state in the browser

    panel.get_by_role("button", name="Updates (1)").click()
    update = panel.locator("details").first
    assert "click → Counter.increment" in update.inner_text() and "1 patch" in update.inner_text()
    update.locator("summary").first.click()
    assert "Counter c1 · edit" in update.inner_text()  # a fine-grained edit of the Counter

    page.keyboard.press("Escape")
    assert page.locator("#rw-devtools").count() == 0
    assert toggle.get_attribute("aria-expanded") == "false"
    assert errors == []
    page.close()
