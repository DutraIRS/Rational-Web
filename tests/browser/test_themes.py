"""The newer components under every theme preset, light and dark: readable text and the structural audit.

Each text is measured against the background it is drawn on (WCAG AA: 4.5 to 1, or 3 to 1 for large text).
Disabled controls are left out, as WCAG does.
"""

from datetime import date

import pytest

from rational import (
    App,
    Badge,
    Button,
    Combobox,
    DataGrid,
    DatePicker,
    FontFace,
    GridColumn,
    Link,
    Main,
    Menu,
    MenuItem,
    Page,
    RadioGroup,
    Row,
    SortableList,
    State,
    Style,
    Text,
    Toast,
    Toasts,
    VirtualList,
)
from rational.assets import Adapter, Asset, bootstrap
from rational.styling.theme import PRESETS
from tests.browser._support import collect_errors, serve
from tests.browser.test_a11y import AUDIT

pytestmark = pytest.mark.browser


def actions(person):
    """What a row may hold: all of it has to be readable on a selected row too."""
    return Row(
        *[Button(v, variant=v, size="sm") for v in ("primary", "secondary", "outline", "ghost", "danger")],
        *[Badge(tone, tone=tone) for tone in ("neutral", "primary", "success", "warning", "danger")],
        Link("Open", href=f"/people/{person['id']}"),
    )


COLUMNS = [
    GridColumn("name", "Name", sortable=True),
    GridColumn("email", "Email"),
    GridColumn("id", "", render=actions),
]
PEOPLE = [{"id": i, "name": f"Person {i}", "email": f"p{i}@example.com"} for i in range(3)]

CONTRAST = """() => {
  const parse = (c) => {  // rgb(0 to 255), or color(srgb 0 to 1) for what color-mix() made
    const n = (c.match(/[\\d.]+/g) || []).map(Number);
    return c.startsWith("color(") ? n.map((v, i) => (i < 3 ? v * 255 : v)) : n;
  };
  const lum = ([r, g, b]) => {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
  };
  const over = (top, under) => {  // top (with alpha) composited over an opaque colour
    const a = top.length > 3 ? top[3] : 1;
    return [0, 1, 2].map((i) => top[i] * a + under[i] * (1 - a));
  };
  const backdrop = (el) => {
    const layers = [];
    for (let n = el; n; n = n.parentElement) {
      const c = parse(getComputedStyle(n).backgroundColor);
      if (c.length > 3 && c[3] === 0) continue;
      layers.push(c);
      if (c.length === 3 || c[3] === 1) break;
    }
    let colour = [255, 255, 255];
    for (const c of layers.reverse()) colour = over(c, colour);
    return colour;
  };
  const problems = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let t = walker.nextNode(); t; t = walker.nextNode()) {
    const el = t.parentElement;
    if (!t.textContent.trim() || !el || el.closest("script, style, template, .rw-sr-only, [hidden]")) continue;
    if (el.closest("button:disabled, input:disabled, [aria-disabled=true]")) continue;
    if (!el.getClientRects().length) continue;
    const style = getComputedStyle(el);
    const bg = backdrop(el);
    const fg = over(parse(style.color), bg);
    const [a, b] = [lum(fg), lum(bg)].sort((x, y) => y - x);
    const ratio = (a + 0.05) / (b + 0.05);
    const size = parseFloat(style.fontSize);
    const large = size >= 24 || (size >= 18.66 && Number(style.fontWeight) >= 700);
    if (ratio < (large ? 3 : 4.5)) {
      problems.push(`${ratio.toFixed(2)}: "${t.textContent.trim().slice(0, 30)}" in <${el.localName}>`);
    }
  }
  return problems;
}"""


def make_app(theme, mode, **options):
    app = App(title="Themes", theme=theme, theme_mode=mode, **options)

    @app.page("/")
    class Home(Page):
        order = State(factory=lambda: ["a", "b", "c"])

        def reordered(self, keys):
            self.order = keys

        def ignore(self, _value):
            pass

        def render(self):
            return Main(
                Menu("Actions", MenuItem("Rename"), MenuItem("Open", href="/x"), id="menu"),
                Toasts(Toast("Saved", tone="success"), Toast("Failed", tone="danger")),
                RadioGroup("Plan", [("free", "Free"), ("pro", "Pro")], value="pro", help="Billed monthly"),
                DatePicker("Start", value=date(2026, 1, 5), help="The first day"),
                Combobox("City", [("ber", "Berlin"), ("par", "Paris")], help="Type to filter"),
                DataGrid(
                    COLUMNS,
                    PEOPLE,
                    caption="People",
                    total=30,  # more than one page: the Previous and Next buttons show
                    page=1,
                    page_size=3,
                    sort="name",
                    on_sort=self.ignore,
                    on_page=self.ignore,
                    selected={1},
                    on_select=self.ignore,
                ),
                VirtualList(rows=[f"Line {i}" for i in range(100)], render_row=Text, row_height=24, label="Log"),
                SortableList(
                    items=self.order, item_key=str, render_item=Text, on_reorder=self.reordered, label="Order"
                ),
            )

    return app


@pytest.fixture(scope="module")
def urls():
    servers, out = [], {}
    for theme in PRESETS:
        for mode in ("light", "dark"):
            server, thread, url = serve(make_app(theme, mode))
            servers.append((server, thread))
            out[theme, mode] = url
    yield out
    for server, thread in servers:
        server.should_exit = True
        thread.join(timeout=5)


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("theme", sorted(PRESETS))
def test_the_newer_components_are_readable_in_every_theme(browser, urls, theme, mode):
    context = browser.new_context(locale="en-US")
    page = context.new_page()
    errors = collect_errors(page)
    page.goto(urls[theme, mode])
    page.wait_for_function("window.rational !== undefined")
    page.locator("input[role=combobox]").click()  # the open list of options is themed too
    page.locator("[role=listbox] [role=option]").first.wait_for()
    assert page.evaluate(CONTRAST) == []
    assert page.evaluate(AUDIT) == []
    page.locator("#menu-button").click()  # its first item has the focus
    page.locator("[role=menuitem]").last.hover()
    assert page.evaluate(CONTRAST) == []
    assert errors == []
    context.close()


# Bootstrap 5.3's own rules for the page's colours, as its stylesheet has them (served here, not fetched).
BOOTSTRAP_BODY = (
    ":root,[data-bs-theme=light]{--bs-body-bg:#fff;--bs-body-color:#212529;--bs-border-color:#dee2e6}"
    "body{margin:0;color:var(--bs-body-color);background-color:var(--bs-body-bg)}"
)


def test_bootstrap_follows_a_dark_theme(browser):
    stylesheet = "https://cdn.example/bootstrap.min.css"
    adapter = Adapter(stylesheets=(Asset(stylesheet),), theme_css=bootstrap().theme_css)
    server, thread, url = serve(make_app("modern", "dark", adapter=adapter))
    context = browser.new_context(locale="en-US")
    page = context.new_page()
    page.route(stylesheet, lambda route: route.fulfill(content_type="text/css", body=BOOTSTRAP_BODY))
    try:
        page.goto(url)
        page.wait_for_function("window.rational !== undefined")
        # Without the adapter's rules, the dark theme's light text sat on Bootstrap's white page.
        assert page.evaluate(CONTRAST) == []
    finally:
        context.close()
        server.should_exit = True
        thread.join(timeout=5)


def test_a_page_loads_the_fonts_it_uses_from_where_they_are(browser):
    app = App(
        fonts=[
            FontFace("Used", "/static/used.woff2", unicode_range="U+0041-005A"),
            FontFace("Unused", "/static/unused.woff2"),
            FontFace("Early", "/static/early.woff2", preload=True),
        ],
    )

    @app.page("/")
    class Home(Page):
        def render(self):
            return Main(Text("ABC", style=Style(font_family="Used, serif")))

    server, thread, url = serve(app)
    page = browser.new_page()
    try:
        asked = []
        page.on("request", lambda request: asked.append(request.url.removeprefix(url)))
        page.goto(url)
        page.evaluate("document.fonts.ready.then(() => null)")
        assert sorted(path for path in asked if path.endswith(".woff2")) == [
            "/static/early.woff2",
            "/static/used.woff2",
        ]
    finally:
        page.close()
        server.should_exit = True
        thread.join(timeout=5)
