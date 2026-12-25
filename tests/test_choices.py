"""A form that sends a choice the page did not offer is refused before its handler runs."""

import enum
from typing import Literal

import pytest
from pydantic import BaseModel

from rational import (
    App,
    Button,
    CheckboxGroup,
    Combobox,
    Component,
    Form,
    Input,
    ModelForm,
    Page,
    RadioGroup,
    Select,
    State,
    Text,
    h,
)
from rational.testing import TestClient

PLANS = ["free", ("pro", "Pro plan")]
REFUSED = [{"field": "plan", "message": "Choose one of the listed options."}]


class Wrap(Component):
    def render(self):
        return h("div", *self.children)


class PlanPicker(Component):
    def render(self):
        return Select("Plan", PLANS)


def open_form(*fields, wrap=lambda form: form):
    """A page with a form of ``fields``, and the list its handler adds each form to."""
    app, got = App(), []

    def save(form: dict):
        got.append(form)

    @app.page("/")
    class Home(Page):
        def render(self):
            return wrap(Form(*(field() for field in fields), Button("Save", type="submit"), on_submit=save))

    return TestClient(app).open("/"), got


def errors(result):
    return result["error"]["details"]


@pytest.mark.parametrize(
    "field",
    [
        lambda: Select("Plan", PLANS),
        lambda: RadioGroup("Plan", PLANS),
        lambda: Combobox("Plan", PLANS),
        lambda: h("div", PlanPicker()),
    ],
    ids=["select", "radio", "combobox", "in a component of its own"],
)
@pytest.mark.parametrize("wrap", [lambda form: form, lambda form: Wrap(Wrap(form))], ids=["page", "child"])
def test_a_choice_that_was_not_offered_is_refused(field, wrap):
    page, got = open_form(field, wrap=wrap)
    for forged in ("enterprise", "Pro plan", "PRO", None, 1, ["pro"], {"pro": 1}):
        result = page.submit({"plan": forged}, check=False)
        if forged == ["pro"]:  # each value of a list is one that was offered; the handler's model says how many
            continue
        assert errors(result) == REFUSED, forged
    got.clear()
    page.submit({"plan": "pro"})
    assert got == [{"plan": "pro"}]


def test_each_value_of_a_group_and_of_a_multiple_select_is_checked():
    page, got = open_form(lambda: CheckboxGroup("Kinds", ["a", "b"]), lambda: Select("Tags", ["x", "y"], multiple=True))
    result = page.submit({"kinds": ["a", "z"], "tags": ["x", "z"]}, check=False)
    assert [d["field"] for d in errors(result)] == ["kinds", "tags"] and got == []
    page.submit({"kinds": [], "tags": ["x", "y"]})
    assert got == [{"kinds": [], "tags": ["x", "y"]}]


def test_a_field_the_browser_leaves_out_is_the_models_to_judge():
    page, got = open_form(lambda: RadioGroup("Plan", PLANS), lambda: Input("Name"))
    page.submit({"name": "Ada"})
    assert got == [{"name": "Ada"}]


def test_an_empty_combobox_passes_unless_it_is_required():
    page, got = open_form(lambda: Combobox("Plan", PLANS))
    page.submit({"plan": ""})
    assert got == [{"plan": ""}]
    page, got = open_form(lambda: Combobox("Plan", PLANS, required=True))
    assert errors(page.submit({"plan": ""}, check=False)) == REFUSED


@pytest.mark.parametrize(
    "field",
    [
        lambda: Select("Plan", PLANS, any_value=True),
        lambda: RadioGroup("Plan", PLANS, any_value=True),
        lambda: CheckboxGroup("Plan", PLANS, any_value=True),
        lambda: Combobox("Plan", PLANS, allow_custom=True),
        lambda: Combobox("Plan", PLANS, on_search=lambda text: None),
        lambda: h("select", h("option", "free"), name="plan"),
        lambda: [Select("Plan", PLANS), Input("Another plan", name="plan")],
    ],
    ids=["select", "radio", "checkboxes", "free text", "searched", "raw", "shares its name"],
)
def test_controls_that_may_send_something_else_are_not_checked(field):
    page, got = open_form(field)
    page.submit({"plan": "enterprise"})
    assert got == [{"plan": "enterprise"}]


def test_the_options_shown_last_count():
    app, got = App(), []

    class Growing(Component):
        all_plans = State(False)

        def show_all(self):
            self.all_plans = True

        def render(self):
            return [
                Button("All plans", on_click=self.show_all),
                Select("Plan", ["free", "pro"] if self.all_plans else ["free"]),
            ]

    @app.page("/")
    class Home(Page):
        def save(self, form: dict):
            got.append(form["plan"])

        def render(self):
            return Form(Growing(), on_submit=self.save)

    page = TestClient(app).open("/")
    assert errors(page.submit({"plan": "pro"}, check=False)) == REFUSED
    page.click("All plans")
    page.submit({"plan": "pro"})
    assert got == ["pro"]


def test_a_forged_change_of_a_select_does_not_reach_its_handler_or_state():
    app = App()

    @app.page("/")
    class Home(Page):
        plan = State("free")
        tags = State(factory=list)
        raw = State("")

        def set_tags(self, tags: list[str]):
            self.tags = tags

        def set_raw(self, value: str):
            self.raw = value

        def render(self):
            return [
                Select("Plan", PLANS, bind=self.bind("plan")),
                Select("Tags", ["x", "y"], multiple=True, on_change=self.set_tags),
                Select("Raw", ["x"], any_value=True, on_change=self.set_raw),
                Text(f"{self.plan}/{','.join(self.tags)}/{self.raw}"),
            ]

    page = TestClient(app).open("/")
    on_change = [node.get("data-rw-on-change") for node in page.dom.find_all("select")]
    assert errors(page.fire(on_change[0], {"value": "enterprise"}, check=False)) == REFUSED
    page.fire(on_change[0], {"value": "pro"})
    assert "error" in page.fire(on_change[1], {"value": ["x", "z"]}, check=False)
    page.fire(on_change[1], {"value": ["x", "y"]})
    page.fire(on_change[2], {"value": "anything"})
    assert "pro/x,y/anything" in page.text


def test_a_model_form_names_every_wrong_field_at_once():
    class Size(enum.Enum):
        SMALL = "s"
        LARGE = "l"

    class Order(BaseModel):
        size: Size
        speed: Literal["slow", "fast"] | None = None
        amount: int

    app = App()

    @app.page("/")
    class Home(Page):
        def save(self, order: Order):
            raise AssertionError("must not run")

        def render(self):
            return ModelForm(Order, on_submit=self.save)

    result = TestClient(app).open("/").submit({"size": "xl", "speed": "warp", "amount": "many"}, check=False)
    assert {d["field"] for d in errors(result)} == {"size", "speed", "amount"}
