"""DataGrid used with the keyboard alone in a real browser: sorting, paging and selecting round-trip the server."""

import pytest

from rational import App, DataGrid, GridColumn, Main, Page, State, Text, grid_view
from tests.browser._support import collect_errors, playwright, serve
from tests.browser.test_a11y import AUDIT

pytestmark = pytest.mark.browser

COLUMNS = [GridColumn("name", "Name", sortable=True), GridColumn("age", "Age", sortable=True)]
ROWS = [{"id": i, "name": f"person{i:02}", "age": 20 + i % 5} for i in range(1, 26)]


def make_app():
    app = App()

    @app.page("/")
    class Home(Page):
        title = "Grid"
        page = State(1, query="page")
        sort = State("name", query="sort")
        selected = State(factory=set)

        def sort_by(self, new: str):
            self.sort, self.page = new, 1

        def go_to(self, number: int):
            self.page = number

        def choose(self, keys: set):
            self.selected = keys

        def render(self):
            view = grid_view(COLUMNS, page=self.page, page_size=10, sort=self.sort, default_sort="name")
            rows = sorted(ROWS, key=lambda r: (r[view.sort or "id"], r["id"]), reverse=view.descending)
            rows = rows[view.offset : view.offset + 10]
            return Main(
                DataGrid(
                    COLUMNS,
                    rows,
                    caption="People",
                    total=len(ROWS),
                    page=view.page,
                    page_size=10,
                    sort=view.sort_text,
                    on_sort=self.sort_by,
                    on_page=self.go_to,
                    selected=self.selected,
                    on_select=self.choose,
                ),
                Text(f"selected={sorted(self.selected)}", id="out"),
            )

    return app


@pytest.fixture
def page(browser):
    server, thread, url = serve(make_app())
    page = browser.new_page()
    page.errors = collect_errors(page)
    page.goto(url)
    yield page
    assert page.errors == []
    page.close()
    server.should_exit = True
    thread.join(timeout=5)


def test_sorting_by_keyboard_keeps_focus_on_the_header_button(page):
    expect = playwright.expect
    name = page.get_by_role("columnheader", name="Name", exact=True)
    age = page.get_by_role("columnheader", name="Age", exact=True)
    expect(name).to_have_attribute("aria-sort", "ascending")
    expect(age).not_to_have_attribute("aria-sort", "ascending")
    button = age.get_by_role("button")
    button.focus()
    page.keyboard.press("Enter")
    expect(age).to_have_attribute("aria-sort", "ascending")
    expect(name).not_to_have_attribute("aria-sort", "ascending")
    expect(button).to_be_focused()  # the patch did not replace the element the user is on
    page.keyboard.press("Space")
    expect(age).to_have_attribute("aria-sort", "descending")
    expect(button).to_be_focused()
    expect(page.get_by_role("cell").nth(2)).to_have_text("24")  # the oldest first


def test_paging_by_keyboard_and_the_end_of_the_list(page):
    expect = playwright.expect
    summary = page.get_by_role("navigation", name="People, pages").locator("p")
    expect(summary).to_have_text("Rows 1 to 10 of 25, page 1 of 3")
    previous = page.get_by_role("button", name="Previous")
    following = page.get_by_role("button", name="Next")
    expect(previous).to_have_attribute("aria-disabled", "true")
    previous.focus()
    page.keyboard.press("Enter")  # unavailable: nothing happens
    expect(summary).to_have_text("Rows 1 to 10 of 25, page 1 of 3")
    following.focus()
    page.keyboard.press("Enter")
    expect(summary).to_have_text("Rows 11 to 20 of 25, page 2 of 3")
    expect(following).to_be_focused()
    page.keyboard.press("Enter")
    expect(summary).to_have_text("Rows 21 to 25 of 25, page 3 of 3")
    expect(following).to_have_attribute("aria-disabled", "true")
    expect(following).to_be_focused()  # still there to be focused: a keyboard user does not lose their place
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Enter")
    expect(summary).to_have_text("Rows 11 to 20 of 25, page 2 of 3")
    assert "page=2" in page.url


def test_selecting_rows_by_keyboard(page):
    expect = playwright.expect
    first = page.get_by_role("checkbox", name="Select person01")
    first.focus()
    page.keyboard.press("Space")
    expect(page.locator("#out")).to_have_text("selected=[1]")
    expect(first).to_be_checked()
    page.get_by_role("checkbox", name="Select all rows on this page").check()
    expect(page.locator("#out")).to_have_text("selected=[1, 2, 3, 4, 5, 6, 7, 8, 9, 10]")
    page.get_by_role("button", name="Next").click()
    expect(page.get_by_role("checkbox", name="Select person11")).not_to_be_checked()
    page.get_by_role("checkbox", name="Select person11").check()
    expect(page.locator("#out")).to_have_text("selected=[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]")
    page.get_by_role("button", name="Previous").click()
    expect(page.get_by_role("checkbox", name="Select all rows on this page")).to_be_checked()
    page.get_by_role("checkbox", name="Select all rows on this page").uncheck()
    expect(page.locator("#out")).to_have_text("selected=[11]")


def test_forged_address_bar_values_do_not_break_the_grid(browser):
    server, thread, url = serve(make_app())
    try:
        page = browser.new_page()
        errors = collect_errors(page)
        page.goto(f"{url}/?sort=-id;drop&page=-3")
        playwright.expect(page.get_by_role("columnheader", name="Name", exact=True)).to_have_attribute(
            "aria-sort", "ascending"
        )
        playwright.expect(page.get_by_role("navigation", name="People, pages").locator("p")).to_contain_text(
            "page 1 of 3"
        )
        assert errors == []
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_structure_is_accessible(page):
    assert page.evaluate(AUDIT) == []
    region = page.get_by_role("region", name="People")
    region.focus()
    playwright.expect(region).to_be_focused()
