"""The style builder in --dev, in a real browser: pick an element, change it on the page, save the code of its style."""

import pytest

from rational import App, Button, Component, Heading, Link, Main, Page, State, Style, Text, h
from tests.browser._support import collect_errors, playwright, serve

pytestmark = pytest.mark.browser
PINK, BLUE = "rgb(255, 0, 102)", "rgb(0, 0, 255)"
# WebKit says this about any <select> on a page with a strict policy: a stylesheet of its own, inside the control
WEBKIT_SELECT = "Refused to apply a stylesheet because its hash, its nonce, or 'unsafe-inline' does not appear"


class Counter(Component):
    count = State(0)

    def increment(self):
        self.count += 1

    def render(self):
        # the style changes with the state, so each update from the server writes the class of the button again
        style = Style(padding_x=18, opacity=1 if self.count % 2 else 0.99)
        return h("button", f"Count {self.count}", on_click=self.increment, style=style)


@pytest.fixture(scope="module")
def site():
    app = App(debug=True, csp=True, client_nav=True, secret_key="k" * 32)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Main(
                Heading("Home", level=1),
                Counter(),
                Button("Sold out", disabled=True, on_click=lambda: None),
                h("p", "Plain"),
                Link("Next", href="/next"),
            )

    @app.page("/next")
    class Next(Page):
        def render(self):
            return Main(Text("The next page"), Button("Work", on_click=lambda: None))

    still = App(debug=True, csp=True, secret_key="k" * 32)

    @still.page("/")
    class Still(Page):
        def render(self):
            return Main(h("p", "No events here"))

    servers = [serve(app), serve(still)]
    yield [url for _, _, url in servers]
    for server, thread, _ in servers:
        server.should_exit = True
        thread.join(timeout=5)


@pytest.fixture
def page(browser, site):
    page = browser.new_page()
    errors = collect_errors(page)
    page.goto(site[0])
    open_builder(page)
    yield page
    page.close()
    assert ours(errors) == []


def ours(errors):
    return [error for error in errors if WEBKIT_SELECT not in error]


def open_builder(page):
    page.get_by_role("button", name="Rational").click()
    page.get_by_role("button", name="Style", exact=True).click()


def pick(page, target):
    page.get_by_role("button", name="Pick an element").click()
    box = target.bounding_box()
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)  # a disabled button too
    option(page, "padding").wait_for()


def option(page, name):
    return page.get_by_role("complementary").get_by_role("group", name=name, exact=True)


def value(page, name):
    return option(page, name).get_by_label(f"{name}: a value of your own")


def saved(page):
    return page.get_by_role("region", name="Saved styles")


def panel_button(page, name):
    return page.get_by_role("complementary").get_by_role("button", name=name, exact=True)


def test_an_element_is_picked_changed_and_saved(page):
    counter = page.get_by_role("button", name="Count")
    pick(page, counter)
    assert counter.inner_text() == "Count 0"  # the click was for the builder
    playwright.expect(page.locator("#rw-devtools")).to_contain_text("button “Count 0” in Counter, ")
    playwright.expect(page.locator("#rw-devtools")).to_contain_text("test_stylebuilder.py:")
    assert value(page, "padding_x").input_value() == "18"  # what the element has already

    option(page, "padding").get_by_role("button", name="lg").click()
    playwright.expect(counter).to_have_css("padding", "24px")
    playwright.expect(value(page, "padding_x")).to_have_value("")  # replaced by the shorthand
    value(page, "background").fill("#ff0066")
    playwright.expect(counter).to_have_css("background-color", PINK)
    panel_button(page, "Save").click()
    playwright.expect(saved(page)).to_contain_text('Style(padding="lg", background="#ff0066")')

    page.get_by_label("the whole style").check()
    panel_button(page, "Save").click()  # again: it takes the place of the first
    playwright.expect(saved(page)).to_contain_text('Style(padding="lg", background="#ff0066", opacity=0.99)')
    assert saved(page).locator("pre").count() == 1


def test_an_update_of_the_page_does_not_take_the_change_away(page):
    counter = page.get_by_role("button", name="Count")
    pick(page, counter)
    value(page, "color").fill("blue")
    playwright.expect(counter).to_have_css("color", BLUE)
    counter.click()
    playwright.expect(counter).to_have_text("Count 1")
    playwright.expect(counter).to_have_css("color", BLUE)


def test_what_was_not_saved_goes_and_what_was_saved_stays(page):
    counter, plain = page.get_by_role("button", name="Count"), page.get_by_text("Plain", exact=True)
    before = counter.evaluate("node => getComputedStyle(node).color")
    pick(page, counter)
    value(page, "color").fill("blue")
    playwright.expect(counter).to_have_css("color", BLUE)

    pick(page, plain)
    playwright.expect(counter).to_have_css("color", before)
    value(page, "color").fill("blue")
    playwright.expect(plain).to_have_css("color", BLUE)
    panel_button(page, "Save").click()
    playwright.expect(saved(page)).to_contain_text('Style(color="blue")')

    pick(page, counter)
    playwright.expect(plain).to_have_css("color", BLUE)
    pick(page, plain)  # and goes on from there
    playwright.expect(value(page, "color")).to_have_value("blue")
    panel_button(page, "Discard").click()
    playwright.expect(plain).not_to_have_css("color", BLUE)

    page.reload()  # as when the app has the new code
    open_builder(page)
    playwright.expect(saved(page)).to_contain_text('Style(color="blue")')
    page.get_by_role("button", name="Remove the code of p “Plain”").click()
    playwright.expect(saved(page)).to_be_hidden()


def test_a_state_and_a_size_are_shown_as_if_they_were_met(page):
    counter = page.get_by_role("button", name="Count")
    pick(page, counter)
    page.mouse.move(1, 1)
    when = page.get_by_label("When the options apply")
    when.select_option("hover")
    value(page, "color").fill("blue")
    playwright.expect(counter).to_have_css("color", BLUE)  # though the pointer is not over it
    when.select_option("viewport.xl")
    playwright.expect(counter).not_to_have_css("color", BLUE)
    option(page, "padding").get_by_role("button", name="none").click()
    playwright.expect(counter).to_have_css("padding", "0px")
    panel_button(page, "Save").click()
    playwright.expect(saved(page)).to_contain_text(
        'Style(hover=Style(color="blue"), viewport={"xl": Style(padding="none")})'
    )
    playwright.expect(when).to_have_value("")


def test_a_wrong_value_is_told_beside_the_option(page):
    pick(page, page.get_by_text("Plain", exact=True))
    value(page, "color").fill("blurple")
    playwright.expect(option(page, "color")).to_contain_text("The browser does not understand color: blurple")
    value(page, "color").fill("red;}")
    playwright.expect(option(page, "color")).to_contain_text("unsafe characters")
    playwright.expect(panel_button(page, "Save")).to_be_disabled()
    option(page, "color").get_by_role("button", name="Take the change of color back").click()
    playwright.expect(option(page, "color")).not_to_contain_text("unsafe characters")
    playwright.expect(panel_button(page, "Save")).to_be_disabled()  # nothing to save


def test_an_option_is_found_and_changed_with_the_keyboard(page):
    page.get_by_role("button", name="The first element in it").press("Enter")  # to the content of the page
    page.get_by_role("button", name="The first element in it").press("Enter")
    page.get_by_role("button", name="The element after it").press("Enter")
    playwright.expect(page.locator("#rw-devtools")).to_contain_text("button “Count 0”")
    page.get_by_role("searchbox", name="Find an option").fill("line hei")
    playwright.expect(value(page, "line_height")).to_be_visible()  # it was behind "More" of a closed group
    playwright.expect(option(page, "padding")).to_be_hidden()
    value(page, "line_height").fill("2")
    value(page, "line_height").press("Shift+ArrowUp")
    playwright.expect(value(page, "line_height")).to_have_value("12")
    value(page, "line_height").press("Escape")  # does not close the panel over the changes
    playwright.expect(value(page, "line_height")).to_be_visible()


def test_a_disabled_button_can_be_picked_and_escape_ends_picking(page):
    pick(page, page.get_by_role("button", name="Sold out"))
    playwright.expect(page.locator("#rw-devtools")).to_contain_text("button “Sold out”")
    page.get_by_role("button", name="Pick an element").click()
    page.keyboard.press("Escape")
    playwright.expect(page.get_by_role("button", name="Pick an element")).to_be_visible()
    page.get_by_role("button", name="Count").click()
    playwright.expect(page.get_by_role("button", name="Count")).to_have_text("Count 1")


def test_the_button_is_there_after_client_side_navigation(page):
    pick(page, page.get_by_text("Plain", exact=True))
    panel_button(page, "Close").click()
    page.get_by_role("link", name="Next").click()
    page.get_by_text("The next page", exact=True).wait_for()
    open_builder(page)
    pick(page, page.get_by_text("The next page", exact=True))


def test_a_page_without_events_has_the_builder_only(browser, site):
    page = browser.new_page()
    errors = collect_errors(page)
    page.goto(site[1])
    page.get_by_role("button", name="Rational").click()
    assert page.get_by_role("button", name="Components").count() == 0
    pick(page, page.get_by_text("No events here", exact=True))
    value(page, "color").fill("blue")
    playwright.expect(page.get_by_text("No events here", exact=True)).to_have_css("color", BLUE)
    assert ours(errors) == []
    page.close()
