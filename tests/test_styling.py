import re
from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rational import App, Page, Text
from rational.export import export_site
from rational.styling import Breakpoint, Style, StyleCompiler, StyleError, StyleSheet, Theme
from rational.styling.theme import BASE_CSS, EIGHT_BIT, EINK, MODERN, PRESETS, RETRO, VAPORWAVE
from rational.testing import TestClient


@pytest.fixture
def compiler():
    return StyleCompiler("modern")


def test_none_means_unspecified_and_merge_is_right_biased():
    merged = Style(padding=4, color="red") | Style(color="blue", margin=2)
    assert merged == Style(padding=4, color="blue", margin=2)
    assert Style(padding=1) | None == Style(padding=1)


@pytest.mark.parametrize(
    ("own", "given", "css"),
    [
        (Style(padding_x=18, padding_y=10), Style(padding=0), "padding:0;"),
        (Style(padding_left=18), Style(padding_x=0), "padding-inline:0;"),
        (Style(margin_top=8), Style(margin_y=0), "margin-block:0;"),
        (Style(row_gap=8), Style(gap=0), "gap:0;"),
        (Style(top=8), Style(inset=0), "inset:0;"),
        (Style(overflow_x="auto"), Style(overflow="hidden"), "overflow:hidden;"),
        (Style(border_left=True, border_color="danger", border_width=4), Style(border=False), "border:0;"),
        (Style(display="grid", direction="row"), Style(layout="vertical"), "display:flex;flex-direction:column;"),
    ],
)
def test_a_shorthand_replaces_the_longhands_it_is_merged_over(compiler, own, given, css):
    assert compiler.compile(own | given).rules[0].endswith("{" + css + "}")
    assert Style(hover=own) | Style(hover=given) == Style(hover=own | given)


@pytest.mark.parametrize(
    ("shorthand", "part", "css"),
    [
        ({"margin": 0}, {"margin_left": 40}, "margin:0;margin-left:40px;"),
        ({"padding": 4}, {"padding_x": 8, "padding_left": 0}, "padding:4px;padding-inline:8px;padding-left:0;"),
        ({"inset": 0}, {"top": 8}, "inset:0;top:8px;"),
    ],
)
def test_a_part_beside_or_merged_over_its_shorthand_wins(compiler, shorthand, part, css):
    beside = Style(**shorthand, **part)
    assert compiler.compile(beside).rules[0].endswith("{" + css + "}")
    assert Style(**shorthand) | Style(**part) == beside


def test_nested_styles_merge_recursively():
    a = Style(hover=Style(color="red", opacity=0.5), viewport={"md": Style(padding=1)})
    b = Style(hover=Style(color="blue"), viewport={"md": Style(margin=2), "lg": Style(gap=1)})
    m = a | b
    assert m.hover == Style(color="blue", opacity=0.5)
    assert m.viewport["md"] == Style(padding=1, margin=2)
    assert m.viewport["lg"] == Style(gap=1)


def test_styles_are_immutable_and_hashable():
    s = Style(padding=1, viewport={"md": Style(padding=2)})
    with pytest.raises(AttributeError):
        s.padding = 2
    with pytest.raises(TypeError):
        s.viewport["lg"] = Style()
    assert hash(s) == hash(Style(padding=1, viewport={"md": Style(padding=2)}))


simple = st.builds(
    Style,
    padding=st.none() | st.integers(0, 40),
    padding_x=st.none() | st.integers(0, 40),
    padding_left=st.none() | st.integers(0, 40),
    color=st.none() | st.sampled_from(["primary", "red", "muted"]),
    gap=st.none() | st.sampled_from(["sm", "md", 3]),
    hover=st.none() | st.builds(Style, color=st.none() | st.sampled_from(["red", "blue"])),
)


@settings(deadline=None)  # correctness, not timing: a busy CI machine must not make it flaky
@given(simple, simple, simple)
def test_merge_is_associative(a, b, c):
    assert (a | b) | c == a | (b | c)


@settings(deadline=None)
@given(simple)
def test_compile_is_deterministic(style):
    assert StyleCompiler().compile(style) == StyleCompiler().compile(style)


def test_units_tokens_and_colors(compiler):
    css = compiler.compile(
        Style(
            padding=12,
            margin=0,
            gap="md",
            width="50%",
            font_size="lg",
            border_radius="full",
            color="on_primary",
            background="#fff",
            shadow="md",
            font_family="mono",
        )
    ).rules[0]
    for expected in (
        "padding:12px",
        "margin:0",
        "gap:var(--rw-space-md)",
        "width:50%",
        "font-size:var(--rw-font-size-lg)",
        "border-radius:var(--rw-radius-full)",
        "color:var(--rw-color-on-primary)",
        "background:#fff",
        "box-shadow:var(--rw-shadow-md)",
        "font-family:var(--rw-font-mono)",
    ):
        assert expected in css


def test_shorthands(compiler):
    css = compiler.compile(
        Style(layout="vertical", padding_x=8, columns=3, column_span=2, border=True, justify="between", transition=True)
    ).rules[0]
    assert "display:flex;flex-direction:column" in css
    assert "padding-inline:8px" in css
    assert "grid-template-columns:repeat(3,minmax(0,1fr))" in css
    assert "grid-column:span 2/span 2" in css
    assert "border:1px solid var(--rw-color-border)" in css
    assert "justify-content:space-between" in css
    assert "transition:color var(--rw-motion)" in css


def test_explicit_display_wins_over_layout(compiler):
    css = compiler.compile(Style(display="inline-flex", layout="horizontal")).rules[0]
    assert css.count("display:") == 1 and "display:inline-flex" in css


def test_line_clamp_writes_the_webkit_box(compiler):
    css = compiler.compile(Style(line_clamp=2)).rules[0]
    assert "display:-webkit-box" in css
    assert "-webkit-line-clamp:2" in css
    assert "-webkit-box-orient:vertical" in css
    assert "overflow:hidden" in css


def test_line_clamp_leaves_an_explicit_display_and_overflow_alone(compiler):
    css = compiler.compile(Style(line_clamp=3, display="block", overflow="auto")).rules[0]
    assert "display:block" in css and "overflow:auto" in css
    assert "display:-webkit-box" not in css and "overflow:hidden" not in css
    assert "-webkit-line-clamp:3" in css and "-webkit-box-orient:vertical" in css


def test_line_clamp_needs_a_number_of_lines():
    with pytest.raises(StyleError, match="number of lines"):
        Style(line_clamp="2")


def test_table_text_and_filter_properties(compiler):
    css = compiler.compile(
        Style(
            border_collapse=True,
            vertical_align="top",
            overflow_wrap="anywhere",
            word_break="break-word",
            filter="drop-shadow(0 1px 2px black)",
        )
    ).rules[0]
    for expected in (
        "border-collapse:collapse",
        "vertical-align:top",
        "overflow-wrap:anywhere",
        "word-break:break-word",
        "filter:drop-shadow(0 1px 2px black)",
    ):
        assert expected in css
    assert "border-collapse:separate" in compiler.compile(Style(border_collapse=False)).rules[0]


def test_the_theme_styles_the_disclosure_and_its_open_from():
    css = MODERN.css("system")
    assert ".rw-disclosure>summary{display:flex" in css and "cursor:pointer" in css
    assert ".rw-disclosure>summary::-webkit-details-marker{display:none}" in css  # Safari's marker
    assert '.rw-disclosure>summary::after{content:"\\25BE"' in css  # the indicator, a themed colour
    assert ".rw-disclosure[open]>summary::after{transform:rotate(180deg)}" in css
    # open_from=lg: always open from 1024px up, with no toggle; the widths live in responsive.py only
    assert "@media (min-width: 1024px){.rw-disclosure[data-open-from=lg]>summary{display:none}" in css
    assert ".rw-disclosure[data-open-from=lg]::details-content{content-visibility:visible;display:contents}}" in css
    assert css.count("data-open-from") == 16  # two rules per default breakpoint


# -- readability -------------------------------------------------------------------------------------------


def _luminance(hex_color: str) -> float:
    """The WCAG 2 relative luminance of a ``#rrggbb`` color."""
    channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4 for channel in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(first: str, second: str) -> float:
    """The WCAG 2 contrast ratio of two ``#rrggbb`` colors: from 1 to 21."""
    lighter, darker = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


_TEXT_ON_COLOR = (
    ("on_background", "background"),
    ("on_surface", "surface"),
    ("on_surface", "surface_alt"),
    ("muted", "surface"),
    ("muted", "background"),
    ("muted", "surface_alt"),
    ("primary", "surface"),  # links
    ("primary", "background"),
    ("danger", "surface"),  # the errors under a field
    ("danger", "background"),
    ("danger", "surface_alt"),
    ("on_primary", "primary"),  # button labels
    ("on_primary", "primary_hover"),
    ("on_secondary", "secondary"),
    ("on_danger", "danger"),
    ("success_text", "surface"),
    ("warning_text", "surface"),
    ("danger_text", "surface"),
)


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("name", sorted(PRESETS))
def test_theme_text_is_readable(name, mode):
    """WCAG AA for normal text: every theme, in both modes, keeps 4.5:1 on its own colors."""
    colors = getattr(PRESETS[name], mode)
    for foreground, background in _TEXT_ON_COLOR:
        assert _contrast(colors[foreground], colors[background]) >= 4.5, (
            f"{name} ({mode}): {foreground} ({colors[foreground]}) on {background} ({colors[background]}) "
            f"is {_contrast(colors[foreground], colors[background]):.2f}:1"
        )


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("name", sorted(PRESETS))
def test_text_on_a_tint_is_readable(name, mode):
    """Badges (their tone, 14%) and the selected rows of a grid (the primary color, 6%) are mixed with the surface."""
    colors = getattr(PRESETS[name], mode)

    def tint(color, share):
        both = zip(bytes.fromhex(colors[color][1:]), bytes.fromhex(colors["surface"][1:]), strict=True)
        return "#" + "".join(f"{round(share * top + (1 - share) * under):02x}" for top, under in both)

    for tone in ("success", "warning", "danger"):
        assert _contrast(colors[f"{tone}_text"], tint(tone, 0.14)) >= 4.5, f"{name} ({mode}): a {tone} badge"
    for text in ("primary", "on_surface", "muted"):
        assert _contrast(colors[text], tint("primary", 0.06)) >= 4.5, f"{name} ({mode}): {text} on a selected row"


def test_identical_styles_share_one_class(compiler):
    a = compiler.compile(Style(padding=1) | Style(color="red"))
    b = compiler.compile(Style(color="red", padding=1))
    assert a.class_name == b.class_name


def test_pseudo_states_and_hover_media(compiler):
    rules = compiler.compile(
        Style(color="red", hover=Style(color="blue"), focus_visible=Style(outline="none"), disabled=Style(opacity=0.5))
    ).rules
    name = compiler.compile(
        Style(color="red", hover=Style(color="blue"), focus_visible=Style(outline="none"), disabled=Style(opacity=0.5))
    ).class_name
    assert rules[1] == f"@media (hover: hover){{.{name}:hover{{color:blue;}}}}"
    assert rules[2] == f".{name}:focus-visible{{outline:none;}}"
    assert rules[3] == f".{name}:disabled,.{name}[aria-disabled=true]{{opacity:0.5;}}"


def test_responsive_rules_are_ordered_mobile_first(compiler):
    compiled = compiler.compile(
        Style(padding=1, viewport={"xl": Style(padding=4), "md": Style(padding=3), "mobile": Style(padding=2)})
    )
    joined = "".join(compiled.rules)
    assert joined.index("max-width: 639.98px") < joined.index("min-width: 768px") < joined.index("min-width: 1280px")


def test_container_queries(compiler):
    compiled = compiler.compile(Style(container={"compact": Style(layout="vertical")}))
    assert compiled.rules[0].startswith("@container (max-width: 479.98px){")


def test_custom_breakpoints():
    compiler = StyleCompiler(breakpoints={"phablet": Breakpoint(min=500, max=700)})
    rule = compiler.compile(Style(viewport={"phablet": Style(gap=1)})).rules[0]
    assert rule.startswith("@media (min-width: 500px) and (max-width: 699.98px)")


def test_unknown_breakpoint_is_an_error(compiler):
    with pytest.raises(StyleError, match="unknown breakpoint"):
        compiler.compile(Style(viewport={"phone": Style(gap=1)}))


@pytest.mark.parametrize("value", ["red;background:url(x)", "}</style><script>", "a{b}", "x/*"])
def test_css_injection_rejected(compiler, value):
    with pytest.raises(StyleError):
        compiler.compile(Style(color=value))


def test_raw_escape_hatch(compiler):
    css = compiler.compile(Style(raw={"text-underline-offset": "3px", "--my-var": "1"})).rules[0]
    assert "text-underline-offset:3px" in css and "--my-var:1" in css
    with pytest.raises(StyleError):
        compiler.compile(Style(raw={"bad prop": "1"}))


def test_stylesheet_dedupes_and_drains(compiler):
    sheet = StyleSheet(compiler)
    a = sheet.use(Style(padding=1))
    assert sheet.use(Style(padding=1)) == a
    assert len(sheet.drain()) == 1
    assert sheet.drain() == []
    sheet.use(Style(padding=2))
    assert len(sheet.drain()) == 1
    sheet.use(Style(padding=3))
    assert "".join(sheet.drain()).count("{") == 1


@pytest.mark.parametrize("name", sorted(PRESETS))
def test_presets_compile(name):
    css = PRESETS[name].css("system")
    assert "--rw-color-primary:" in css
    assert "prefers-color-scheme: dark" in css
    assert ":focus-visible" in css and "prefers-reduced-motion" in css


def test_retro_is_square_flat_and_still():
    css = RETRO.css("system")
    assert '--rw-font-body:"Helvetica Neue"' in css and "--rw-radius-md:3px" in css and "--rw-motion:0ms" in css
    assert PRESETS["retro"] is RETRO


def test_eink_is_black_white_and_still():
    css = EINK.css("system")
    assert set(EINK.light.values()) == set(EINK.dark.values()) == {"#000000", "#ffffff"}
    assert all(EINK.light[name] != EINK.dark[name] for name in EINK.light)  # one is the negative of the other
    assert "--rw-motion:0ms" in css and set(EINK.shadows.values()) == {"none"}
    assert not re.search(r"#[0-9a-f]{3,8}|rgb|color-mix|opacity:0?\.", EINK.rules), "a color of its own is not swapped"


def test_8bit_has_no_curve_no_blur_and_no_fade():
    css = EIGHT_BIT.css("system")
    assert PRESETS["8bit"] is EIGHT_BIT
    assert set(EIGHT_BIT.radius.values()) == {"0"} and "--rw-motion:0ms" in css
    for shadow in ",".join(EIGHT_BIT.shadows.values()).split(","):
        assert re.match(r"-?\w+ -?\w+ (var|rgb)\(", shadow.strip()), f"{shadow} is blurred"


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_vaporwave_text_is_readable_on_its_gradients_and_its_grid(mode):
    """Text may lie on each part of the scene behind the page, and on both ends of the gradients."""
    colors = getattr(VAPORWAVE, mode)
    assert PRESETS["vaporwave"] is VAPORWAVE
    assert _contrast(colors["on_primary"], colors["neon"]) >= 4.5
    for text in ("on_background", "muted", "primary", "danger"):
        for behind in ("sky", "sun", "dusk", "grid"):
            assert _contrast(colors[text], colors[behind]) >= 4.5, f"{mode}: {text} on {behind}"
            assert _contrast(colors["neon"], colors[behind]) >= 3, (
                f"{mode}: the end of a title on {behind}"
            )  # large text


def test_a_themes_own_rules_come_after_the_base_styles():
    dotted = replace(MODERN, rules="hr{border-style:dotted}")
    assert dotted.css("system") == MODERN.css("system") + "hr{border-style:dotted}"
    assert dotted.with_colors(light={"primary": "#ff0066"}).rules == dotted.rules
    assert BASE_CSS in dotted.css("system")
    with pytest.raises(ValueError, match="rules is CSS"):
        replace(MODERN, rules="</style><script>alert(1)</script>")


def test_fixed_light_mode_still_allows_explicit_dark():
    css = MODERN.css("light")
    assert "prefers-color-scheme" not in css
    assert ":root[data-theme=dark]" in css


def test_theme_validation_and_overrides():
    with pytest.raises(ValueError, match="missing colors"):
        Theme(name="broken", light={"primary": "#000"}, dark={})
    brand = MODERN.with_colors(light={"primary": "#ff0066", "brand": "#123456"})
    assert "brand" in brand.color_names
    css = StyleCompiler(brand).compile(Style(color="brand")).rules[0]
    assert "var(--rw-color-brand)" in css


def test_values_outside_a_properties_known_keywords_are_still_checked():
    """A value that is not a str skips the check at construction; compiling must still catch it (review Q4)."""
    import enum

    class Sneaky(enum.Enum):
        X = "x"

        def __str__(self):
            return "center;}body{display:none"

    with pytest.raises(StyleError):
        StyleCompiler(MODERN).compile(Style(justify=Sneaky.X))


@pytest.mark.parametrize(
    "value", ["(", "[", "'", '"', "url(x", "rgb(0 0 0]", ")", "\\", "'a\\'", "'a\nb'", "url('x)", "red;", "a}", "/*"]
)
def test_a_value_cannot_switch_off_the_rules_after_it(value):
    """A page's rules share one style sheet: an open quote or bracket would swallow all the ones that follow."""
    with pytest.raises(StyleError, match="unsafe"):
        Style(background=value)
    with pytest.raises(StyleError, match="unsafe"):
        Style(raw={"background": value})
    with pytest.raises(StyleError, match="unsafe"):
        MODERN.with_colors(light={"primary": value})


@pytest.mark.parametrize(
    "value",
    ["url('a (1).png')", "calc((1px + 2px) * 3)", "[full-start] 1fr [full-end]", "'\\''", '"a b"\n"c d"', "\\2713 "],
)
def test_a_value_with_closed_quotes_and_brackets_is_fine(value):
    assert Style(raw={"grid-template": value})
    assert MODERN.with_colors(light={"primary": value})


def test_a_themes_token_names_are_checked_too():
    with pytest.raises(ValueError, match="cannot be the name"):
        MODERN.with_colors(light={"x:red}body{display": "none"})


# -- the page itself (<html>) -------------------------------------------------------------------------------


def root_app(root_style=None, page_style=None, **options):
    app = App(root_style=root_style, **options)

    @app.page("/")
    class Home(Page):
        root_style = page_style

        def render(self):
            return Text("hello")

    return app


def test_the_page_itself_takes_a_style_like_any_other():
    style = Style(overflow_y="scroll", raw={"scroll-padding-top": "4rem"}, viewport={"mobile": Style(padding="md")})
    css = root_app(style).theme_css
    assert "html{overflow-y:scroll;scroll-padding-top:4rem;}" in css
    assert css.endswith("{html{padding:var(--rw-space-md);}}")  # after the theme's own rules, so it wins
    with pytest.raises(StyleError):
        root_app(Style(overflow_y="}body{display:none"))


def test_a_site_with_its_own_css_can_still_style_the_page():
    app = root_app(Style(overflow_y="scroll"), theme=None)
    page = TestClient(app).http.get("/").text
    assert app.theme_css == "html{overflow-y:scroll;}" and app.theme_href in page
    assert root_app(theme=None).theme_href is None  # nothing to send: no stylesheet, as before


def test_a_page_adds_to_the_apps_style_and_wins():
    app = root_app(Style(overflow_y="scroll", cursor="default"), Style(overflow_y="hidden"))
    assert "html{overflow-y:hidden;cursor:default;}</style>" in TestClient(app).http.get("/").text
    alone = root_app(None, Style(overflow_y="hidden"))
    assert "html{overflow-y:hidden;}</style>" in TestClient(alone).http.get("/").text


def test_a_page_may_choose_its_root_style_when_it_mounts():
    app = App()

    @app.page("/{kind}")
    class Board(Page):
        kind: str

        def mount(self):
            if self.kind == "board":
                self.root_style = Style(overflow_y="hidden")

        def render(self):
            return Text(self.kind)

    client = TestClient(app)
    assert "html{overflow-y:hidden;}" in client.http.get("/board").text
    assert "html{overflow-y:hidden;}" not in client.http.get("/list").text


def test_the_root_style_outlives_a_new_style_sheet():
    """The browser drops every rule when a page's style sheet starts again: the page's own one must come back."""
    sheet = StyleSheet(StyleCompiler("modern"))
    sheet.use_root(Style(overflow_y="hidden"))
    first = sheet.use(Style(color="primary"))
    assert "html{overflow-y:hidden;}" in sheet.drain()
    sheet.restart()
    rules = sheet.drain()
    assert rules == ["html{overflow-y:hidden;}"] and first not in "".join(rules)


async def test_the_root_style_is_in_a_static_export(tmp_path):
    await export_site(root_app(Style(overflow_y="scroll"), Style(cursor="default")), tmp_path)
    assert "html{overflow-y:scroll;}" in (tmp_path / "_rational" / "theme.css").read_text(encoding="utf-8")
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "html{overflow-y:scroll;cursor:default;}" in page
