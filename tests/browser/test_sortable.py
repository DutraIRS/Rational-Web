"""SortableList in a real browser: the mouse, the keyboard and the Move buttons put the rows in order."""

import pytest

from rational import App, Page, SortableList, State, Text
from tests.browser._support import collect_errors, playwright, serve

pytestmark = pytest.mark.browser

FRUIT = {"a": "Apple", "b": "Banana", "c": "Cherry"}


@pytest.fixture(scope="module")
def url():
    app = App()

    @app.page("/")
    class Home(Page):
        order = State(factory=lambda: ["a", "b", "c"])

        def reordered(self, keys):
            self.order = keys

        def render(self):
            return SortableList(
                items=self.order,
                item_key=str,
                render_item=lambda key: Text(FRUIT[key]),
                item_label=FRUIT.get,
                on_reorder=self.reordered,
                label="Fruit",
            )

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
    page.wait_for_function("window.rational !== undefined")
    yield page
    assert page.errors == []
    context.close()


def expect_order(page, names):
    playwright.expect(page.locator("li")).to_have_count(len(names))
    for i, name in enumerate(names):
        playwright.expect(page.locator("li").nth(i)).to_have_attribute("aria-label", name)


def test_the_mouse_drops_a_row_in_the_place_of_another(page):
    page.drag_and_drop("li[aria-label=Apple]", "li[aria-label=Cherry]")
    expect_order(page, ["Banana", "Cherry", "Apple"])


def test_the_keyboard_picks_a_row_up_and_drops_it_elsewhere(page):
    page.locator("li[aria-label=Cherry]").focus()
    page.keyboard.press("Space")
    page.keyboard.press("ArrowDown")  # the first place in the list: Apple's
    playwright.expect(page.locator("li[aria-label=Apple]")).to_have_attribute("data-rw-drop-over", "")
    page.keyboard.press("Space")
    expect_order(page, ["Cherry", "Apple", "Banana"])
    playwright.expect(page.locator("#rw-announcer")).to_contain_text("Dropped Cherry on Apple")


def test_the_move_buttons_work_by_mouse(page):
    page.get_by_role("button", name="Move Cherry up").click()
    expect_order(page, ["Apple", "Cherry", "Banana"])


def test_a_move_button_keeps_the_focus_as_its_row_moves(page):
    page.get_by_role("button", name="Move Cherry up").focus()  # as Tab would
    page.keyboard.press("Enter")
    expect_order(page, ["Apple", "Cherry", "Banana"])
    page.keyboard.press("Enter")  # still on Cherry's button, which moved with its row
    expect_order(page, ["Cherry", "Apple", "Banana"])
    up = page.get_by_role("button", name="Move Cherry up")
    playwright.expect(up).to_be_disabled()
    playwright.expect(up).to_be_focused()  # not lost: the next Tab goes to the button beside it
