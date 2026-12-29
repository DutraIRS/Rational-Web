"""The style builder of --dev, on the server: the form, a style with changes over it, and its Python code."""

import json
from dataclasses import fields

import pytest

from rational import App, Button, Page, Style, h
from rational.dev import STYLE_FORM_PATH, STYLE_PATH, STYLE_SCRIPT_PATH
from rational.stylebuilder import CHOICES, code, form, plain, read
from rational.styling import StyleCompiler
from rational.styling.theme import MODERN
from rational.testing import TestClient

BOX = Style(padding_x=18, padding_y=10, hover=Style(color="primary"))
NESTED = Style(
    padding=4,
    font_family='"Vollkorn", serif',
    transition=True,
    hover=Style(color="red"),
    viewport={"md": Style(padding="lg", hover=Style(opacity=0.5)), "lg": Style(padding=0, gap="sm")},
    raw={"text-underline-offset": "3px"},
)


def client(*, debug=True):
    app = App(debug=debug, secret_key="k" * 32)

    @app.page("/")
    class Home(Page):
        def render(self):
            return h("div", Button("Save", on_click=lambda: None), h("p", "x", style=BOX, id="box"))

    return TestClient(app)


def ask(client, changes, when="", style=BOX):
    client.http.get("/")
    query = {"class": client.app.compiler.compile(style).class_name, "changes": json.dumps(changes), "when": when}
    return client.http.get(STYLE_PATH, params=query)


def test_every_option_of_a_style_is_in_the_form_once():
    compiler = StyleCompiler("modern")
    data = form(compiler)
    names = [option["name"] for group in data["groups"] for option in (*group["main"], *group["more"])]
    whole = {*names, *data["states"], "viewport", "container"}
    assert len(names) == len(set(names)) and whole == {f.name for f in fields(Style) if f.init}
    assert set(CHOICES) <= set(names)


def test_every_choice_of_the_form_is_a_value_that_compiles():
    compiler = StyleCompiler(MODERN.with_colors(light={"brand": "#f06"}, dark={"brand": "#f6a"}))
    options = [o for group in form(compiler)["groups"] for o in (*group["main"], *group["more"])]
    for option in options:
        for choice in option.get("choices", ()):
            assert compiler.compile(Style(**{option["name"]: choice["value"]})).rules
    background = next(option for option in options if option["name"] == "background")
    assert {"value": "brand"} in background["choices"]  # a colour of the app's own theme


def test_changes_are_merged_over_the_style_of_the_class():
    answer = ask(client(), {"padding": 4, "hover": {"opacity": 0.5}}).json()
    assert answer["known"] is True
    assert answer["style"] == {"padding": 4, "hover": {"color": "primary", "opacity": 0.5}}
    assert answer["code"] == {
        "changes": "Style(padding=4, hover=Style(opacity=0.5))",
        "whole": 'Style(padding=4, hover=Style(color="primary", opacity=0.5))',
    }
    assert answer["class"] in answer["rules"][0] and "padding:4px" in answer["rules"][0]
    assert answer["css"] == [[["padding"], "padding", "4px"], [["hover", "opacity"], "opacity", "0.5"]]


@pytest.mark.parametrize("when", ["hover", "viewport.md"])
def test_a_condition_is_shown_as_if_it_were_met(when):
    changes = {"color": "red", "hover": {"color": "blue"}, "viewport": {"md": {"color": "blue"}}}
    answer = ask(client(), changes, when).json()
    assert "color:blue;" in answer["rules"][0] and "@media" not in answer["rules"][0]
    assert answer["code"]["changes"].startswith('Style(color="red"')  # only the preview differs


@pytest.mark.parametrize(
    ("changes", "path", "message"),
    [
        ({"colour": "red"}, ["colour"], "no option 'colour'"),
        ({"hover": {"layout": "diagonal"}}, ["hover", "layout"], "layout must be"),
        ({"color": "red;}"}, ["color"], "unsafe characters"),
        ({"viewport": {"huge": {"padding": 1}}}, ["viewport"], "unknown breakpoint 'huge'"),
        ({"hover": 3}, ["hover"], "has no attribute"),
        ([1], [], "not a JSON object"),
    ],
)
def test_a_wrong_change_is_named(changes, path, message):
    answer = ask(client(), changes)
    assert answer.status_code == 200  # a 4xx would fill the console of the browser while a value is typed
    assert answer.json()["error"]["path"] == path and message in answer.json()["error"]["message"]


def test_a_condition_that_a_style_does_not_have_is_refused():
    assert "error" in ask(client(), {}, "items").json()


@pytest.mark.parametrize("style", [Style(), BOX, NESTED, NESTED | Style(grow=1, shadow="lg", cursor="pointer")])
def test_the_code_and_the_repr_of_a_style_make_the_same_style(style):
    names = {"Style": Style}
    assert eval(code(style), names) == style
    assert eval(repr(style), names) == style
    assert read(StyleCompiler("modern"), json.loads(json.dumps(plain(style)))) == style


def test_long_code_is_laid_out_as_ruff_does():
    assert code(NESTED) == (
        "Style(\n"
        "    padding=4,\n"
        "    font_family='\"Vollkorn\", serif',\n"
        "    transition=True,\n"
        '    hover=Style(color="red"),\n'
        "    viewport={\n"
        '        "md": Style(padding="lg", hover=Style(opacity=0.5)),\n'
        '        "lg": Style(gap="sm", padding=0),\n'
        "    },\n"
        '    raw={"text-underline-offset": "3px"},\n'
        ")"
    )


def test_outside_of_dev_there_is_no_builder():
    production = client(debug=False)
    assert STYLE_SCRIPT_PATH not in production.http.get("/").text
    for path in (STYLE_SCRIPT_PATH, STYLE_FORM_PATH, STYLE_PATH):
        assert production.http.get(path).status_code == 404
    assert production.app.compiler.styles is None  # and nothing is kept for it
    assert STYLE_SCRIPT_PATH in client().http.get("/").text
