"""SortableList inside a client component, in a real browser: the list runs there, so the mouse, the keyboard
and the Move buttons put the rows in order without a request, and a row's own controls reach their component."""

import pytest

from rational import App, Column, I18n, Page, SortableList, State, Text, h
from rational.client import ClientComponent
from tests.browser._support import collect_errors, playwright, serve

pytestmark = pytest.mark.browser

FRUIT = {"a": "Apple", "b": "Banana", "c": "Cherry"}


class Basket(ClientComponent):
    order = State(factory=lambda: ["a", "b", "c"])
    eaten = State(factory=list)

    def reordered(self, keys: list):
        self.order = keys

    def eat(self, key: str):
        self.eaten = [*self.eaten, key]

    def row(self, key: str):
        return h("span", Text(FRUIT[key]), h("button", f"Eat {FRUIT[key]}", type="button",
                                              on_click=lambda key=key: self.eat(key)))  # fmt: skip

    def render(self):
        return Column(
            SortableList(
                items=self.order,
                item_key=lambda key: key,
                render_item=self.row,
                item_label=lambda key: FRUIT[key],
                on_reorder=self.reordered,
                label="Fruit",
            ),
            Text(f"Order {''.join(self.order)}", id="order"),
            Text(f"Eaten {''.join(self.eaten)}", id="eaten"),
        )


class Numbered(ClientComponent):
    order = State(factory=lambda: ["a", "b"])

    def reordered(self, keys: list):
        self.order = keys

    def render(self):
        return SortableList(items=self.order, item_key=lambda key: key, render_item=lambda key: Text(FRUIT[key]),
                            on_reorder=self.reordered, label="Fruit")  # fmt: skip


@pytest.fixture(scope="module")
def url():
    pt = {"rw.sortable.item": "item {position}", "rw.sortable.move_up": "Subir {item}"}
    app = App(i18n=I18n({"en": {}, "pt": pt}))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Basket()

    @app.page("/numbered")
    class Plain(Page):
        def render(self):
            return Numbered()

    server, thread, url = serve(app)
    yield url
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def page(browser, url):
    context = browser.new_context(locale="en-US")
    page = context.new_page()
    page.errors = collect_errors(page)
    page.posts = []
    page.on("request", lambda r: page.posts.append(r.url) if r.method == "POST" else None)
    page.goto(url)
    page.wait_for_function("document.querySelector('rw-island') && document.querySelector('rw-island').__rw")
    yield page
    assert page.errors == []
    assert page.posts == []  # it all happens in the browser
    context.close()


def expect_order(page, names):
    playwright.expect(page.locator("li")).to_have_count(len(names))
    for i, name in enumerate(names):
        playwright.expect(page.locator("li").nth(i)).to_have_attribute("aria-label", name)


def test_the_first_paint_comes_from_the_server(page):
    assert page.locator("ul[aria-label=Fruit] > li").count() == 3
    playwright.expect(page.get_by_role("button", name="Move Apple up")).to_be_disabled()


def test_the_mouse_drops_a_row_in_the_place_of_another(page):
    page.drag_and_drop("li[aria-label=Apple]", "li[aria-label=Cherry]")
    expect_order(page, ["Banana", "Cherry", "Apple"])
    playwright.expect(page.locator("#order")).to_have_text("Order bca")


def test_the_keyboard_picks_a_row_up_and_drops_it_elsewhere(page):
    page.locator("li[aria-label=Cherry]").focus()
    page.keyboard.press("Space")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Space")
    expect_order(page, ["Cherry", "Apple", "Banana"])


def test_the_move_buttons_work(page):
    page.get_by_role("button", name="Move Cherry up").click()
    expect_order(page, ["Apple", "Cherry", "Banana"])
    page.get_by_role("button", name="Move Apple down").click()
    expect_order(page, ["Cherry", "Apple", "Banana"])
    playwright.expect(page.get_by_role("button", name="Move Banana down")).to_be_disabled()


def test_a_rows_own_controls_reach_the_component_that_made_them(page):
    page.get_by_role("button", name="Move Cherry up").click()
    page.get_by_role("button", name="Eat Cherry").click()
    page.get_by_role("button", name="Eat Apple").click()
    playwright.expect(page.locator("#eaten")).to_have_text("Eaten ca")


def test_rows_without_a_label_are_numbered_in_the_visitors_language(browser, url):
    context = browser.new_context(locale="pt-BR")
    page = context.new_page()
    page.goto(url + "/numbered")
    page.wait_for_function("document.querySelector('rw-island') && document.querySelector('rw-island').__rw")
    playwright.expect(page.get_by_role("button", name="Subir item 2")).to_be_visible()
    page.get_by_role("button", name="Subir item 2").click()
    playwright.expect(page.locator("li").first).to_have_text("Banana↑↓")
    playwright.expect(page.get_by_role("button", name="Move item 2 down")).to_be_disabled()  # untranslated: English
    context.close()
