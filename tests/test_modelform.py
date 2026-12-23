import datetime
import enum
from typing import Literal

import pytest
from pydantic import BaseModel, Field

from rational import App, Component, ModelForm, Page, State, Text
from rational.testing import TestClient


class Role(enum.Enum):
    admin = "admin"
    guest = "guest"


class Signup(BaseModel):
    username: str = Field(min_length=3, max_length=20, description="Public name")
    email: str
    password: str = Field(min_length=8)
    age: int = Field(ge=18, le=120)
    newsletter: bool = False
    role: Role = Role.guest
    plan: Literal["free", "pro"] | None = None
    bio: str = Field(default="", max_length=500)


def render(form):
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return form

    with TestClient(app) as client:
        return client.open("/").html


def test_controls_follow_the_annotations():
    html = render(ModelForm(Signup, on_submit=lambda: None))
    assert 'name="username"' in html and 'minlength="3"' in html and 'maxlength="20"' in html
    assert "Public name" in html
    assert 'type="email"' in html and 'type="password"' in html
    assert 'type="number"' in html and 'min="18"' in html and 'max="120"' in html
    assert 'type="checkbox"' in html and "<select" in html and "<textarea" in html
    assert "Guest" in html and ">pro<" in html
    assert html.count("<select") == 1 and "required" in html  # plan is optional: a select with an empty choice
    assert 'role="radiogroup"' in html and html.count('type="radio"') == 2  # role: two options, answered


def test_values_errors_and_password_redaction():
    html = render(
        ModelForm(
            Signup,
            values={"username": "ada", "password": "secret-value", "role": Role.admin},
            errors={"email": "Already taken"},
            exclude=("bio",),
        )
    )
    assert 'value="ada"' in html and "secret-value" not in html
    assert "Already taken" in html and "<textarea" not in html


def test_submit_label_and_disabled():
    html = render(ModelForm(Signup, submit_label="Join", disabled=True))
    assert "Join" in html and "disabled" in html


def test_disabled_reaches_every_kind_of_control():
    class Everything(BaseModel):
        name: str
        bio: str = Field("", json_schema_extra={"widget": "textarea"})
        color: Literal["red", "blue"] = "red"
        active: bool = False

    html = render(ModelForm(Everything, disabled=True))
    assert html.count("disabled") >= 5  # every control and the button
    for tag in ("<input", "<textarea", "<select"):
        assert all("disabled" in part.split(">")[0] for part in html.split(tag)[1:]), tag


def test_model_instance_supplies_values():
    html = render(ModelForm(Signup, values=Signup(username="grace", email="g@x.io", password="longenough", age=30)))
    assert 'value="grace"' in html and 'value="30"' in html


def test_end_to_end_validation_shows_under_the_field():
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Join()

    class Join(Component):
        done = State("")

        def submit(self, data: Signup):
            self.done = data.username

        def render(self):
            return [ModelForm(Signup, on_submit=self.submit), Text(f"hi {self.done}")]

    with TestClient(app) as client:
        view = client.open("/")
        bad = view.submit({"username": "ab", "email": "e", "password": "x", "age": "5"}, check=False)
        assert bad["error"]["code"] == "validation_error"
        assert {d["field"] for d in bad["error"]["details"]} == {"username", "password", "age"}
        ok = view.submit({"username": "ada", "email": "a@b.c", "password": "longenough", "age": "30", "role": "guest"})
        assert "error" not in ok
        assert "hi ada" in view.text


@pytest.mark.parametrize("kwargs", [{"exclude": ("nope",)}])
def test_unknown_exclude_is_ignored(kwargs):
    assert ModelForm(Signup, **kwargs).tag == "form"


def test_a_few_required_options_become_radio_buttons_and_more_become_a_select():
    class Form(BaseModel):
        size: Literal["s", "m", "l", "xl"]
        country: Literal["a", "b", "c", "d", "e"]
        tier: Literal["x", "y"] | None = None
        shade: Literal["dark", "light"] = Field("dark", json_schema_extra={"widget": "select"})
        fruit: Literal["apple", "pear"] = Field("pear", json_schema_extra={"widget": "combobox"})
        mood: Literal["a", "b", "c", "d", "e", "f"] = Field("a", json_schema_extra={"widget": "radio"})

    html = render(ModelForm(Form))
    assert html.count('role="radiogroup"') == 2 and html.count('type="radio"') == 4 + 6
    assert html.count("<select") == 3 and 'role="combobox"' in html
    assert 'name="fruit"' in html and 'value="pear"' in html and 'type="hidden"' in html


def test_a_date_field_gets_a_date_picker_with_its_limits():
    class Trip(BaseModel):
        start: datetime.date = Field(ge=datetime.date(2026, 1, 1), lt=datetime.date(2027, 1, 1))
        end: datetime.date | None = Field(None, gt=datetime.date(2026, 1, 1))

    html = render(ModelForm(Trip, values={"start": datetime.date(2026, 5, 6)}))
    assert html.count('type="date"') == 2 and 'value="2026-05-06"' in html
    assert 'min="2026-01-01"' in html and 'max="2026-12-31"' in html and 'min="2026-01-02"' in html


def test_radio_and_date_fields_validate_on_submit_and_show_errors_under_the_field():
    class Trip(BaseModel):
        size: Literal["s", "m"]
        start: datetime.date = Field(ge=datetime.date(2026, 1, 1))

    app = App()

    @app.page("/")
    class Home(Page):
        done = State("")

        def submit(self, data: Trip):
            self.done = f"{data.size} {data.start}"

        def render(self):
            return [ModelForm(Trip, on_submit=self.submit), Text(f"done={self.done}")]

    with TestClient(app) as client:
        view = client.open("/")
        bad = view.submit({"size": "xl", "start": "2025-01-01"}, check=False)
        assert {d["field"] for d in bad["error"]["details"]} == {"size", "start"}
        view.submit({"size": "m", "start": "2026-03-04"})
        assert "done=m 2026-03-04" in view.text


class Trip(BaseModel):
    name: str
    nights: int | None = None
    start: datetime.date | None = None
    board: Literal["half", "full"] | None = None
    nickname: str | None = None


def test_an_optional_field_left_empty_is_none():
    got = []
    app = App()

    @app.page("/")
    class Home(Page):
        def save(self, trip: Trip):
            got.append(trip)

        def render(self):
            return ModelForm(Trip, on_submit=self.save)

    with TestClient(app) as client:
        client.open("/").submit({"name": "Rome", "nights": "", "start": "", "board": "", "nickname": ""})
    assert got == [Trip(name="Rome", nickname="")]  # text may be empty


def test_a_wrong_submit_handler_fails_when_the_form_renders():
    with pytest.raises(TypeError, match="at most one argument"):
        ModelForm(Trip, on_submit=lambda a, b: None)


def test_a_box_that_starts_ticked_can_be_unticked():
    """A browser sends nothing for an unticked box, which must not bring the model's default back."""

    class Prefs(BaseModel):
        name: str = ""
        newsletter: bool = True
        tips: bool | None = True
        built: bool = Field(default_factory=lambda: True)
        unsure: bool | None = None
        internal: bool = True

    got = []
    app = App()

    @app.page("/")
    class Home(Page):
        def save(self, data: Prefs):
            got.append(data)

        def render(self):
            return ModelForm(Prefs, on_submit=self.save, exclude=("internal",))

    view = TestClient(app).open("/")
    form = view.dom.find_all("form")[0]
    view.fire(form.attrs["data-rw-on-submit"], {"form": {"name": "ada"}})
    assert got[-1] == Prefs(name="ada", newsletter=False, tips=False, built=False, unsure=None, internal=True)
    view.submit({"name": "ada"})  # as the page shows it
    assert (got[-1].newsletter, got[-1].tips) == (True, True)


def test_a_required_box_must_still_be_ticked():
    class Terms(BaseModel):
        accept: bool

    app = App()

    @app.page("/")
    class Home(Page):
        def save(self, data: Terms):
            raise AssertionError("not reached")

        def render(self):
            return ModelForm(Terms, on_submit=self.save)

    assert TestClient(app).open("/").submit({}, check=False)["error"]["code"] == "validation_error"
