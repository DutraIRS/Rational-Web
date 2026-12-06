"""VirtualList in a real browser: however it is scrolled, the rows in view arrive, and few rows are in the page."""

import pytest

from rational import App, Page, Text, VirtualList
from tests.browser._support import collect_errors, playwright, serve

pytestmark = pytest.mark.browser

LINES = [f"line {i}" for i in range(10_000)]


@pytest.fixture(scope="module")
def url():
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return VirtualList(rows=LINES, render_row=Text, row_height=20, height=200, label="Log")

    server, thread, url = serve(app)
    yield url
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def page(browser, url):
    context = browser.new_context(locale="en-US")
    page = context.new_page()
    page.errors = collect_errors(page)
    page.goto(url)
    yield page
    assert page.errors == []
    context.close()


def test_the_list_is_as_long_as_all_its_rows_but_holds_only_a_few(page):
    region = page.get_by_role("region", name="Log")
    assert region.evaluate("(el) => el.scrollHeight") == 10_000 * 20
    assert page.locator("li").count() == 20


def test_scrolling_brings_in_the_rows_now_in_view(page):
    region = page.get_by_role("region", name="Log")
    region.evaluate("(el) => { el.scrollTop = 50000; }")
    playwright.expect(page.get_by_text("line 2500", exact=True)).to_be_in_viewport()
    assert page.locator("li").count() <= 30
    assert region.evaluate("(el) => el.scrollTop") == pytest.approx(50_000, abs=1)  # the rows moved, not the view
    region.evaluate("(el) => { el.scrollTop = 100; }")
    playwright.expect(page.get_by_text("line 5", exact=True)).to_be_in_viewport()


def test_the_keyboard_scrolls_it_to_the_end(page):
    region = page.get_by_role("region", name="Log")
    region.focus()
    page.keyboard.press("End")
    playwright.expect(page.get_by_text("line 9999", exact=True)).to_be_in_viewport()
    assert region.evaluate("(el) => el.scrollTop + el.clientHeight") == pytest.approx(10_000 * 20, abs=2)
