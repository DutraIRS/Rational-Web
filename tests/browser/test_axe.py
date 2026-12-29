"""axe-core over every component, in every theme: WCAG 2.2 level AA, as far as a program can tell.

Then what it cannot see: the keyboard, a page 320 pixels wide (400% zoom), the system's own high-contrast colors and
people who asked for less motion.
"""

import re
from datetime import date

import pytest
from pydantic import BaseModel, Field

from rational import (
    App,
    Avatar,
    Badge,
    Button,
    ButtonLink,
    Card,
    Checkbox,
    CheckboxGroup,
    Combobox,
    DataGrid,
    DatePicker,
    Disclosure,
    Divider,
    Footer,
    Form,
    GridColumn,
    Header,
    Heading,
    Image,
    Input,
    Link,
    Main,
    Menu,
    MenuItem,
    Modal,
    Nav,
    Page,
    RadioGroup,
    Row,
    Select,
    Skeleton,
    SortableList,
    State,
    Style,
    Table,
    Tabs,
    Text,
    Textarea,
    Toast,
    Toasts,
    VirtualList,
    h,
    js,
)
from rational.styling.theme import PRESETS
from tests.browser._support import axe_problems, collect_errors, playwright, serve
from tests.browser.conftest import ENGINE
from tests.browser.test_a11y import PIXEL
from tests.examples.conftest import load_example

pytestmark = pytest.mark.browser

COLUMNS = [GridColumn("name", "Name", sortable=True), GridColumn("role", "Role")]
PEOPLE = [{"id": 1, "name": "Ada", "role": "Admin"}, {"id": 2, "name": "Bob", "role": "User"}]
TONES = ("neutral", "primary", "success", "warning", "danger")
VARIANTS = ("primary", "secondary", "outline", "ghost", "danger")


class Everything(Page):
    title = "Everything"

    def nothing(self):
        pass

    def ignore(self, _value):
        pass

    def render(self):
        return h(
            "div",
            Header(
                Heading("Components", level=1),
                Nav(Row(Link("Home", href="/"), Link("Docs", href="/docs")), aria_label="Main"),
                style=Style(padding="md"),
            ),
            Main(
                Row(*[Button(v.title(), variant=v) for v in VARIANTS], Button("Off", disabled=True), wrap=True),
                Row(ButtonLink("Go", href="/x"), Button("Small", size="sm"), Avatar("Ada Lovelace"), wrap=True),
                Row(*[Badge(tone, tone=tone) for tone in TONES], Image(PIXEL, alt="Logo"), wrap=True),
                Text("Text with a ", Link("link inside", href="/x"), " of a sentence."),
                Card(Heading("Card", level=2), Text("In a card", color="muted")),
                Form(
                    Input("Email", type="email", help="We never share it", placeholder="you@example.com"),
                    Input("Name", error="Required"),
                    Textarea("Bio"),
                    Select("Plan", ["Free", "Pro"], help="Billed monthly"),
                    Checkbox("Subscribe"),
                    RadioGroup("Size", ["S", "M"], help="Of the shirt", error="Choose one"),
                    CheckboxGroup("Kinds", ["a", "b"], help="Any of them"),
                    DatePicker("Start", min=date(2026, 1, 1)),
                    Combobox("City", [("ber", "Berlin"), ("par", "Paris")], help="Type to filter"),
                    Button("Send", type="submit"),
                    on_submit=self.nothing,
                ),
                Table(["Name", "Role"], [["Ada", "Admin"]], caption="People"),
                DataGrid(
                    COLUMNS,
                    PEOPLE,
                    caption="Grid",
                    total=40,
                    page=2,
                    page_size=10,
                    sort="name",
                    on_sort=self.ignore,
                    on_page=self.ignore,
                    selected={1},
                    on_select=self.ignore,
                ),
                Tabs([("Alpha", Text("a")), ("Beta", Text("b"))], id="tabs"),
                Menu("Actions", MenuItem("Rename"), MenuItem("Open", href="/x"), id="menu"),
                Button("Open dialog", on_click=js.open_dialog("#dialog")),
                Modal(Text("Body"), Button("OK"), id="dialog", title="Confirm"),
                Disclosure("More", Text("Hidden text")),
                Skeleton(),
                Divider(),
                VirtualList(rows=[f"Line {i}" for i in range(99)], render_row=Text, row_height=30, label="Log"),
                SortableList(
                    items=["Alpha", "Beta"], item_key=str, render_item=Text, on_reorder=self.ignore, label="Order"
                ),
                Toasts(Toast("Saved", tone="success"), Toast("Failed", tone="danger")),
            ),
            Footer(Text("The end", color="muted")),
        )


@pytest.fixture(scope="module")
def urls():
    servers, out = [], {}
    for theme in PRESETS:
        app = App(theme=theme)
        app.page("/")(Everything)
        server, thread, out[theme] = serve(app)
        servers.append((server, thread))
    yield out
    for server, _ in servers:
        server.should_exit = True
    for _, thread in servers:
        thread.join(timeout=5)


@pytest.fixture
def open_page(browser):
    """``open_page(url, forced_colors="active")``: a page of its own, which must not log an error."""
    contexts = []

    def go(url, **options):
        context = browser.new_context(locale="en-US", **options)
        page = context.new_page()
        contexts.append((context, collect_errors(page)))
        page.goto(url)
        if page.locator("#rw-manifest").count():  # a page with nothing to click has no script to wait for
            page.wait_for_function("window.rational !== undefined")
        return page

    yield go
    for context, errors in contexts:
        assert errors == []
        context.close()


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("theme", sorted(PRESETS))
def test_axe_finds_nothing_in_any_theme(open_page, urls, theme, mode):
    page = open_page(urls[theme], color_scheme=mode)
    assert axe_problems(page) == []
    page.locator("summary").click()
    page.locator("#menu-button").click()
    page.get_by_role("menuitem", name="Rename").wait_for()
    assert axe_problems(page) == []
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Open dialog").click()
    page.get_by_role("dialog").wait_for()
    assert axe_problems(page) == []


def test_the_sign_in_pages_as_a_whole(open_page, tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    server, thread, url = serve(load_example("user-platform").app)
    try:
        page = open_page(f"{url}/login")
        assert axe_problems(page) == []
        page.goto(f"{url}/signup")
        assert axe_problems(page) == []
        for label, text in (("Name", "Ada"), ("Email", "ada@example.com"), ("Confirm password", "different one")):
            page.get_by_label(label).fill(text)
        page.get_by_label("Password", exact=True).fill("correct horse")
        page.get_by_role("button", name="Create account").click()
        page.get_by_text("Passwords do not match").wait_for()
        assert axe_problems(page) == []  # with an error under a field
        page.get_by_label("Confirm password").fill("correct horse")
        page.get_by_role("button", name="Create account").click()
        page.get_by_text("Welcome, Ada").wait_for()
        assert axe_problems(page) == []
        page.goto(f"{url}/settings")
        assert axe_problems(page) == []
    finally:
        server.should_exit = True
        thread.join(timeout=5)


@pytest.mark.parametrize(
    "name", ["blog", "counter", "cv-portfolio", "dashboard", "hello", "media", "social-network", "todos"]
)
def test_the_first_page_of_each_example(open_page, tmp_path, monkeypatch, name):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{(tmp_path / 'test.db').as_posix()}")
    monkeypatch.setenv("BLOG_PASSWORD", "correct horse")
    server, thread, url = serve(load_example(name).app)
    try:
        assert axe_problems(open_page(url)) == []
    finally:
        server.should_exit = True
        thread.join(timeout=5)


SIDEWAYS = """() => {
  const width = document.documentElement.clientWidth, out = [];
  const scrolls = (el) => el && (getComputedStyle(el).overflowX !== "visible" || scrolls(el.parentElement));
  for (const el of document.querySelectorAll("body *")) {
    const box = el.getBoundingClientRect();
    if (box.width && box.right > width + 1 && !scrolls(el.parentElement)) out.push(el.outerHTML.slice(0, 120));
  }
  return out;
}"""


def test_nothing_is_cut_off_at_400_percent_zoom(open_page, urls):
    page = open_page(urls["modern"], viewport={"width": 320, "height": 256})  # 1280 by 1024, four times larger
    assert page.evaluate(SIDEWAYS) == []
    page.get_by_role("button", name="Open dialog").click()
    box = page.get_by_role("dialog").bounding_box()
    assert box["x"] >= 0 and box["y"] >= 0 and box["x"] + box["width"] <= 320 and box["y"] + box["height"] <= 256


def test_nothing_moves_for_who_asked_for_less_motion(open_page, urls):
    moving = """() => document.getAnimations()
      .filter((a) => a.effect.getTiming().duration > 1)  // the reset leaves 0.01 ms, so that their end still fires
      .map((a) => a.effect.target.outerHTML.slice(0, 120))"""
    page = open_page(urls["modern"], reduced_motion="no-preference")
    assert page.evaluate(moving), "the skeleton shimmers: without that, this test would prove nothing"
    page = open_page(urls["modern"], reduced_motion="reduce")
    page.locator("summary").click()
    page.locator("#menu-button").click()
    assert page.evaluate(moving) == []


@pytest.mark.skipif(ENGINE == "webkit", reason="Safari has no forced colors")
@pytest.mark.parametrize("theme", ["modern", "eink"])
def test_what_is_chosen_shows_in_the_systems_own_colors(open_page, urls, theme):
    """Forced colors drop our backgrounds and colors: a state that only they show would be invisible."""
    page = open_page(urls[theme], forced_colors="active")
    looks = """(el) => {
      const s = getComputedStyle(el);
      return [s.backgroundColor, s.color, s.borderBottom, s.outline].join();
    }"""
    chosen, other = page.get_by_role("tab", name="Alpha"), page.get_by_role("tab", name="Beta")
    assert chosen.evaluate(looks) != other.evaluate(looks)
    page.get_by_role("combobox", name="City").click()
    page.keyboard.press("ArrowDown")
    page.get_by_role("option", name="Berlin", selected=True).wait_for()
    chosen, other = page.get_by_role("option", name="Berlin"), page.get_by_role("option", name="Paris")
    assert chosen.evaluate(looks) != other.evaluate(looks)


FOCUSED = """() => {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  const s = getComputedStyle(el);
  const name = el.getAttribute("aria-label") || el.labels?.[0]?.textContent || el.textContent || el.id;
  return [name.trim().slice(0, 40), s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0];
}"""


@pytest.mark.parametrize("forced", ["none", "active"])
def test_the_keyboard_reaches_everything_and_shows_where_it_is(open_page, urls, forced):
    if forced == "active" and ENGINE == "webkit":
        pytest.skip("Safari has no forced colors")
    page = open_page(urls["modern"], forced_colors=forced)
    stops = []
    for _ in range(100):
        page.keyboard.press("Tab")
        stop = page.evaluate(FOCUSED)
        if stop is None:
            break
        stops.append(stop)
    names = [name for name, _ in stops]
    if ENGINE != "webkit":  # Safari's Tab leaves links out, unless its settings say otherwise
        assert "Home" in names
    for name in ("Email", "Plan", "Subscribe", "City", "Send", "Alpha", "Actions", "Open dialog", "More", "Log"):
        assert any(name in stop for stop in names), f"{name} is not reached: {names}"
    assert "Beta" not in names, "tabs are one stop: the arrow keys move between them"
    # Chrome draws the focus of a date field on its day, month and year, which a page cannot see.
    assert [name for name, visible in stops if not visible and "Start" not in name] == []


# -- what a screen reader is told when the page changes -------------------------------------------------------


class Order(BaseModel):
    email: str = Field(min_length=3)
    copies: int = Field(ge=1)


def make_shop():
    app = App(title="Shop", client_nav=True)

    @app.page("/")
    class Shop(Page):
        saved = State(False)

        def order(self, form: Order):
            self.saved = True

        def render(self):
            return Main(
                Heading("Order", level=1),
                Form(
                    Input("Email"),
                    Input("Copies", help="At least one"),
                    Button("Send", type="submit"),
                    on_submit=self.order,
                ),
                Toasts(Toast("Thank you") if self.saved else None),
                Link("Terms", href="/terms"),
            )

    @app.page("/terms")
    class Terms(Page):
        title = "Terms"

        def render(self):
            return Main(Heading("Terms", level=1), Text("Be kind."))

    return app


def test_changes_are_announced(open_page):
    server, thread, url = serve(make_shop())
    expect = playwright.expect
    try:
        page = open_page(url)
        page.evaluate("window.toasts = document.querySelector('main > [aria-live=polite]')")
        page.get_by_label("Email").fill("ada@example.com")
        page.get_by_label("Copies").fill("0")
        page.get_by_role("button", name="Send").click()

        # The focus goes to the first field with an error, and the error is part of its description.
        copies = page.get_by_label("Copies")
        expect(copies).to_be_focused()
        expect(copies).to_have_attribute("aria-invalid", "true")
        expect(copies).to_have_accessible_description(re.compile("At least one.*greater than or equal to 1"))

        # A toast appears inside a region that was there before it: a new region would not be read out.
        copies.fill("2")
        page.get_by_role("button", name="Send").click()
        expect(page.get_by_text("Thank you")).to_be_visible()
        assert page.evaluate("window.toasts.isConnected && window.toasts.textContent.includes('Thank you')")

        # After client-side navigation, reading goes on from the new page's content.
        page.get_by_role("link", name="Terms").click()
        expect(page).to_have_title(re.compile("^Terms"))
        expect(page.get_by_role("main")).to_be_focused()
        expect(page.locator("#rw-announcer")).to_have_text(page.title())
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_the_title_is_announced_after_a_page_load_in_safari(browser):
    """VoiceOver often says nothing there. With other browsers the screen reader says the title itself."""
    app = App()

    @app.page("/")
    class Home(Page):
        title = "Home"

        def render(self):
            return Main(
                Heading("Home", level=1),
                Button("Save", on_click=lambda: None),
                Heading("Prices", level=2, id="prices"),
                Button("Buy", on_click=lambda: None),
            )

    @app.page("/search")
    class Search(Page):
        title = "Search"

        def render(self):
            return Main(Heading("Search", level=1), Input("Words", autofocus=True), Button("Go", on_click=lambda: None))

    safari = browser.browser_type.name == "webkit"
    server, thread, url = serve(app)
    try:
        page = browser.new_page()
        announcer = page.locator("#rw-announcer")
        page.goto(url)
        page.wait_for_timeout(1500)
        assert announcer.all_text_contents() == (["Home"] if safari else [])
        assert page.get_by_role("status").count() == 0  # so that an app's own status is the only one
        assert page.evaluate("document.activeElement.id") == ("rw-announcer" if safari else "")  # else it is cut off
        page.keyboard.press("Tab")
        playwright.expect(page.get_by_role("button", name="Save")).to_be_focused()  # the first one, as without it

        page.goto(f"{url}/search")
        page.wait_for_timeout(1500)
        playwright.expect(page.get_by_label("Words")).to_be_focused()
        assert "".join(announcer.all_text_contents()) == ""  # the screen reader reads the field

        page.goto(f"{url}/#prices")
        page.wait_for_timeout(1500)
        assert announcer.all_text_contents() == (["Home"] if safari else [])
        page.keyboard.press("Tab")
        playwright.expect(page.get_by_role("button", name="Buy")).to_be_focused()  # goes on from that place
    finally:
        server.should_exit = True
        thread.join(timeout=5)
