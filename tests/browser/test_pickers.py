"""Radio group, date picker and combobox, used with the keyboard alone in a real browser."""

import datetime

import pytest

from rational import App, Combobox, DatePicker, Form, Main, Page, RadioGroup, State, Text
from tests.browser._support import collect_errors, playwright, serve
from tests.browser.test_a11y import AUDIT

pytestmark = pytest.mark.browser

CITIES = [("ber", "Berlin"), ("bru", "Brussels"), ("par", "Paris"), ("rom", "Rome")]
PLANS = [("free", "Free"), ("pro", "Pro"), ("team", "Team")]


def make_app():
    app = App()

    @app.page("/")
    class Home(Page):
        title = "Pickers"
        plan = State("free")
        day = State(None)
        city = State("")
        found = State(factory=list)
        searches = State(0)
        submitted = State("")

        def pick_day(self, value: datetime.date | None):
            self.day = value

        def search(self, text: str):
            self.searches += 1
            self.found = [(f"id{i}", f"{text}-{i}") for i in range(30) if text]

        def send(self, form: dict):
            self.submitted = repr(sorted(form.items()))

        def render(self):
            return Main(
                RadioGroup("Plan", PLANS, bind=self.bind("plan"), direction="horizontal"),
                DatePicker(
                    "Start",
                    value=self.day,
                    min=datetime.date(2026, 1, 1),
                    max=datetime.date(2026, 12, 31),
                    on_change=self.pick_day,
                ),
                Combobox("City", CITIES, bind=self.bind("city")),
                Combobox("Place", self.found, on_search=self.search, max_options=8),
                Form(Combobox("Home town", CITIES, name="town"), on_submit=self.send),
                Text(f"plan={self.plan}", id="plan-out"),
                Text(f"day={self.day}", id="day-out"),
                Text(f"city={self.city}", id="city-out"),
                Text(f"searches={self.searches}", id="search-out"),
                Text(f"sent={self.submitted}", id="sent-out"),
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


def typed(page, day):
    """The digits that fill the date field's segments, in the order the browser's locale shows them."""
    order = page.evaluate(
        "() => new Intl.DateTimeFormat().formatToParts(new Date(2026, 5, 15))"
        ".map((p) => p.type).filter((t) => ['day', 'month', 'year'].includes(t))"
    )
    digits = {"day": f"{day.day:02}", "month": f"{day.month:02}", "year": f"{day.year}"}
    return "".join(digits[part] for part in order)


def engine(page):
    return page.context.browser.browser_type.name


def enter(page, field, day):
    """Type a date into the field from its first part. Tab would move between the parts (month, day, year)."""
    field.evaluate("(e) => e.blur()")
    field.focus()
    if engine(page) == "webkit":  # WebKit's Linux build takes no typing in a date field: set it as a picker would
        field.fill(day.isoformat())
    else:
        page.keyboard.type(typed(page, day))


def test_radio_group_by_keyboard(page):
    expect = playwright.expect
    group = page.get_by_role("radiogroup", name="Plan")
    expect(group).to_be_visible()
    expect(page.get_by_role("radio", name="Free")).to_be_checked()
    page.keyboard.press("Tab")
    expect(page.get_by_role("radio", name="Free")).to_be_focused()  # Tab enters at the chosen option
    page.keyboard.press("ArrowRight")
    expect(page.get_by_role("radio", name="Pro")).to_be_checked()
    expect(page.locator("#plan-out")).to_have_text("plan=pro")
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("radio", name="Team")).to_be_focused()
    expect(page.locator("#plan-out")).to_have_text("plan=team")
    page.keyboard.press("ArrowRight")  # wraps to the first, except in WebKit's Linux build: it stops at the last
    if engine(page) != "webkit":
        expect(page.get_by_role("radio", name="Free")).to_be_checked()
    page.keyboard.press("Tab")  # leaves the group as one stop
    expect(page.get_by_role("radio", name="Pro")).not_to_be_focused()
    expect(page.get_by_role("radio", name="Team")).not_to_be_focused()


def test_date_picker_by_keyboard_and_refusal_of_a_date_outside_the_limits(page):
    expect = playwright.expect
    start = page.get_by_label("Start")
    enter(page, start, datetime.date(2026, 6, 15))
    expect(page.locator("#day-out")).to_have_text("day=2026-06-15")
    expect(start).to_have_value("2026-06-15")
    enter(page, start, datetime.date(2020, 1, 1))  # before min: the native control accepts it, the server refuses it
    error = page.locator("[data-rw-error-for=start]")
    expect(error).to_have_text("Choose a date on or after 2026-01-01.")
    expect(start).to_have_attribute("aria-invalid", "true")
    expect(page.locator("#day-out")).to_have_text("day=2026-06-15")
    enter(page, start, datetime.date(2026, 7, 4))
    expect(page.locator("#day-out")).to_have_text("day=2026-07-04")
    expect(error).to_be_hidden()


def test_static_combobox_by_keyboard(page):
    expect = playwright.expect
    box = page.get_by_role("combobox", name="City")
    listbox = page.get_by_role("listbox", name="City")
    box.focus()
    expect(box).to_have_attribute("aria-expanded", "false")
    page.keyboard.press("ArrowDown")
    expect(box).to_have_attribute("aria-expanded", "true")
    expect(listbox.get_by_role("option")).to_have_count(4)
    first = listbox.get_by_role("option", name="Berlin")
    expect(first).to_have_attribute("aria-selected", "true")
    expect(box).to_have_attribute("aria-activedescendant", first.get_attribute("id"))
    page.keyboard.press("ArrowUp")  # wraps to the last
    expect(listbox.get_by_role("option", name="Rome")).to_have_attribute("aria-selected", "true")
    page.keyboard.press("Escape")
    expect(box).to_have_attribute("aria-expanded", "false")
    expect(listbox).to_be_hidden()
    assert box.get_attribute("aria-activedescendant") is None
    expect(box).to_be_focused()


def test_static_combobox_filters_and_chooses(page):
    expect = playwright.expect
    box = page.get_by_role("combobox", name="City")
    listbox = page.get_by_role("listbox", name="City")
    box.focus()
    page.keyboard.type("ro")
    expect(listbox.get_by_role("option")).to_have_count(1)
    expect(page.get_by_role("status").first).to_contain_text("1 result available")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(box).to_have_value("Rome")
    expect(listbox).to_be_hidden()
    expect(page.locator("#city-out")).to_have_text("city=rom")
    box.fill("zzz")  # a strict combobox goes back to the choice when it loses focus
    expect(page.get_by_role("status").first).to_have_text("No results")
    page.keyboard.press("Tab")
    expect(box).to_have_value("Rome")
    expect(page.locator("#city-out")).to_have_text("city=rom")
    box.fill("")
    page.keyboard.press("Tab")
    expect(page.locator("#city-out")).to_have_text("city=")
    box.focus()
    page.keyboard.type("paris")  # text that is exactly an option is that option
    page.keyboard.press("Tab")
    expect(page.locator("#city-out")).to_have_text("city=par")


def test_combobox_with_the_mouse_and_in_a_form(page):
    expect = playwright.expect
    town = page.get_by_role("combobox", name="Home town")
    town.click()
    page.get_by_role("option", name="Paris").click()
    expect(town).to_have_value("Paris")
    town.focus()
    page.keyboard.press("Enter")  # list is closed: Enter submits the form with the option's value
    expect(page.locator("#sent-out")).to_contain_text("('town', 'par')")


def test_enter_that_chooses_an_option_does_not_submit_the_form(page):
    expect = playwright.expect
    town = page.get_by_role("combobox", name="Home town")
    town.focus()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(town).to_have_value("Berlin")
    expect(page.locator("#sent-out")).to_have_text("sent=")


def test_server_loaded_combobox_is_debounced_and_bounded(page):
    expect = playwright.expect
    box = page.get_by_role("combobox", name="Place")
    box.focus()
    page.keyboard.type("abc", delay=10)
    expect(page.get_by_role("listbox", name="Place").get_by_role("option")).to_have_count(8)
    expect(box).to_have_attribute("aria-expanded", "true")
    expect(page.locator("#search-out")).to_have_text("searches=1")  # three keystrokes, one request
    expect(page.get_by_role("status").nth(1)).to_contain_text("Showing the first 8")
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("option", name="abc-0")).to_have_attribute("aria-selected", "true")
    page.keyboard.press("Enter")
    expect(box).to_have_value("abc-0")


def test_structure_is_accessible_and_every_control_shows_focus(page):
    assert page.evaluate(AUDIT) == []
    seen = {}
    page.locator("body").click(position={"x": 1, "y": 1})
    for _ in range(12):
        page.keyboard.press("Tab")
        focus = page.evaluate(
            "() => { const e = document.activeElement; const s = getComputedStyle(e);"
            " return [e.tagName, e.id, s.outlineStyle, parseFloat(s.outlineWidth)]; }"
        )
        if focus[0] == "BODY":
            break
        seen.setdefault(focus[1], focus)  # a date field has several stops (its segments) inside one element
    assert len(seen) == 5  # a radio group (one stop), the date, three comboboxes
    assert all(style != "none" and width > 0 for _, _, style, width in seen.values()), seen
