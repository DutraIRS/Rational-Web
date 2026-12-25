"""Radio group, checkbox group, date picker and combobox: markup, binding, and refusing values they did not offer."""

import datetime
import enum
from typing import Literal

import pytest
from pydantic import BaseModel

from rational import (
    App,
    Checkbox,
    CheckboxGroup,
    Column,
    Combobox,
    Component,
    DatePicker,
    Form,
    Page,
    RadioGroup,
    State,
    Text,
    js,
)
from rational.bots import limit
from rational.testing import TestClient

PLANS = [("free", "Free"), ("pro", "Pro"), ("team", "Team")]
KINDS = [("a", "A"), ("b", "B"), ("c", "C")]


def html_of(node):
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return node

    with TestClient(app) as client:
        return client.open("/").html


def open_page(page_cls):
    app = App()
    app.page("/")(page_cls)
    return TestClient(app).open("/")


def dom_of(node):
    class Home(Page):
        def render(self):
            return node

    return open_page(Home).dom


def handler_of(page, tag, event="change"):
    return page.dom.find_all(tag)[0].attrs[f"data-rw-on-{event}"]


def combobox_handler(page):
    """A strict combobox keeps its value, and so its change handler, in a hidden input."""
    return page.dom.find_all("input", type="hidden")[0].attrs["data-rw-on-change"]


def label_target(dom, label):
    """The control that the ``<label>`` containing ``label`` points at."""
    (lab,) = [el for el in dom.find_all("label") if el.text == label]
    (control,) = dom.find_all(id=lab.attrs["for"])
    return control


def refused(page):
    error = page.last["error"]
    assert error["code"] == "validation_error"
    return error["details"][0]


# -- RadioGroup -----------------------------------------------------------------------------


def test_radio_group_is_a_labelled_fieldset_of_native_radios():
    html = html_of(RadioGroup("Plan", PLANS, value="pro", help="Billed monthly", required=True))
    assert "<fieldset" in html and 'role="radiogroup"' in html and "<legend" in html and "Plan</legend>" in html
    assert html.count('type="radio"') == 3 and html.count('name="plan"') == 3
    assert html.count("checked") == 1
    assert 'aria-required="true"' in html and html.count(" required") == 3
    assert "Billed monthly" in html and "aria-describedby" in html and "-help" in html


def test_radio_group_ids_and_labels_match():
    page = open_page(type("P", (Page,), {"render": lambda self: RadioGroup("Plan", PLANS)}))
    radios = page.dom.find_all("input", type="radio")
    labels = {el.attrs["for"]: el for el in page.dom.find_all("label")}
    assert {r.attrs["id"] for r in radios} == set(labels)
    assert [labels[r.attrs["id"]].text for r in radios] == ["Free", "Pro", "Team"]


def test_radio_group_direction_error_and_hidden_label():
    vertical = html_of(RadioGroup("Plan", PLANS))
    horizontal = html_of(RadioGroup("Plan", PLANS, direction="horizontal"))
    assert vertical != horizontal
    shown = html_of(RadioGroup("Plan", PLANS, error="Pick one"))
    assert 'aria-invalid="true"' in shown and "Pick one" in shown
    assert "rw-sr-only" in html_of(RadioGroup("Plan", PLANS, hide_label=True))


@pytest.mark.parametrize(
    "options",
    [[], ["a", "a"], [("", "None"), "b"]],
    ids=["empty", "repeated", "empty value"],
)
def test_radio_group_refuses_options_it_cannot_render(options):
    with pytest.raises(ValueError, match="RadioGroup needs"):
        RadioGroup("Plan", options)


def test_radio_group_passing_both_bind_and_handler_fails():
    class Home(Page):
        plan = State("free")

        def render(self):
            return RadioGroup("Plan", PLANS, bind=self.bind("plan"), on_change=lambda v: None)

    with pytest.raises(TypeError, match="not both"):
        open_page(Home)


class PlanPage(Page):
    plan = State("free")
    calls = State(0)

    def choose(self, value: str):
        self.plan = value
        self.calls += 1

    def render(self):
        return [RadioGroup("Plan", PLANS, value=self.plan, on_change=self.choose), Text(f"{self.plan}/{self.calls}")]


def test_radio_group_choice_reaches_the_handler():
    page = open_page(PlanPage)
    page.fire(handler_of(page, "fieldset"), {"value": "team"})
    assert "team/1" in page.text
    assert 'value="team"' in page.html


def test_forged_radio_value_is_refused_and_the_handler_does_not_run():
    page = open_page(PlanPage)
    handler = handler_of(page, "fieldset")
    for forged in ("admin", "", "Pro", "pro ", None, 7, ["pro"], {"value": "pro"}):
        page.fire(handler, {"value": forged})
        assert "error" in page.last, forged
    assert "free/0" in page.text
    assert refused(page) is not None


def test_radio_group_bind_stores_the_choice():
    class Home(Page):
        plan = State("free")

        def render(self):
            return [RadioGroup("Plan", PLANS, bind=self.bind("plan")), Text(f"plan={self.plan}")]

    page = open_page(Home)
    page.fire(handler_of(page, "fieldset"), {"value": "pro"})
    assert "plan=pro" in page.text
    page.fire(handler_of(page, "fieldset"), {"value": "nope"})
    assert "plan=pro" in page.text


def test_disabled_radio_group_has_no_handler_to_forge():
    html = html_of(RadioGroup("Plan", PLANS, disabled=True, on_change=lambda v: None))
    assert "data-rw-on-change" not in html and html.count("disabled") >= 3


def test_radio_group_keeps_limit_marks_of_the_handler():
    class Home(Page):
        hits = State(0)

        @limit("1/minute")
        def choose(self, value: str):
            self.hits += 1

        def render(self):
            return [RadioGroup("Plan", PLANS, on_change=self.choose), Text(f"hits={self.hits}")]

    page = open_page(Home)
    handler = handler_of(page, "fieldset")
    page.fire(handler, {"value": "pro"})
    page.fire(handler, {"value": "team"}, check=False)
    assert "hits=1" in page.text


# -- DatePicker -----------------------------------------------------------------------------

JAN = datetime.date(2026, 1, 1)
DEC = datetime.date(2026, 12, 31)


def test_date_picker_is_a_labelled_native_date_input_with_typed_limits():
    html = html_of(DatePicker("Start", value=datetime.date(2026, 3, 4), min=JAN, max=DEC, help="Pick"))
    assert 'type="date"' in html and 'value="2026-03-04"' in html
    assert 'min="2026-01-01"' in html and 'max="2026-12-31"' in html
    assert "aria-describedby" in html
    dom = dom_of(DatePicker("Start", help="Pick"))
    assert label_target(dom, "Start").attrs["type"] == "date"


def test_date_picker_accepts_an_iso_string_and_drops_the_time_of_a_datetime():
    assert 'value="2026-03-04"' in html_of(DatePicker("Start", value="2026-03-04"))
    assert 'value="2026-03-04"' in html_of(DatePicker("Start", value=datetime.datetime(2026, 3, 4, 13, 5)))
    assert "value=" not in html_of(DatePicker("Start"))


class TripPage(Page):
    start = State(None)
    log = State(factory=list)

    def pick(self, value: datetime.date | None):
        self.start = value
        self.log = [*self.log, repr(value)]

    def render(self):
        return [
            DatePicker("Start", value=self.start, min=JAN, max=DEC, on_change=self.pick),
            Text("log=" + ",".join(self.log)),
        ]


def test_date_picker_hands_the_handler_a_date():
    page = open_page(TripPage)
    page.fire(handler_of(page, "input", "input"), {"value": "2026-06-15"})
    assert "datetime.date(2026, 6, 15)" in page.text and 'value="2026-06-15"' in page.html
    page.fire(handler_of(page, "input", "input"), {"value": ""})
    assert "None" in page.text


@pytest.mark.parametrize(
    "forged",
    ["2025-12-31", "2027-01-01", "0001-01-01", "9999-12-31", "2026-02-30", "2026-13-01", "20260615", "2026-W24-1",
     "2026-6-15", "2026-06-15T10:00", " 2026-06-15", "tomorrow", "275760-09-13", 20260615, None, ["2026-06-15"]],
)  # fmt: skip
def test_date_outside_min_max_or_malformed_is_refused(forged):
    page = open_page(TripPage)
    page.fire(handler_of(page, "input", "input"), {"value": forged})
    assert "error" in page.last
    assert "log=" in page.text and "date" not in page.text.split("log=")[1]


def test_required_date_refuses_an_empty_value():
    class Home(Page):
        def pick(self, value: datetime.date | None):
            raise AssertionError("must not run")

        def render(self):
            return DatePicker("Start", required=True, on_change=self.pick)

    page = open_page(Home)
    page.fire(handler_of(page, "input", "input"), {"value": ""})
    assert refused(page) == {"field": "start", "message": "Choose a date."}


def test_date_refusal_names_the_field_and_the_limit():
    page = open_page(TripPage)
    page.fire(handler_of(page, "input", "input"), {"value": "2025-12-31"})
    assert refused(page) == {"field": "start", "message": "Choose a date on or after 2026-01-01."}
    page.fire(handler_of(page, "input", "input"), {"value": "2027-01-01"})
    assert refused(page)["message"] == "Choose a date on or before 2026-12-31."


def test_date_picker_bind_stores_dates_or_iso_text():
    class Dates(Page):
        when = State(None)

        def render(self):
            return [DatePicker("Start", bind=self.bind("when")), Text(f"when={self.when!r}")]

    class Texts(Page):
        when = State("2026-01-02")

        def render(self):
            return [DatePicker("Start", bind=self.bind("when")), Text(f"when={self.when!r}")]

    dates = open_page(Dates)
    dates.fire(handler_of(dates, "input", "input"), {"value": "2026-05-06"})
    assert "datetime.date(2026, 5, 6)" in dates.text
    texts = open_page(Texts)
    texts.fire(handler_of(texts, "input", "input"), {"value": "2026-05-06"})
    assert "'2026-05-06'" in texts.text


def test_date_picker_in_a_form_is_just_a_named_control():
    html = html_of(Form(DatePicker("Birthday", name="birthday")))
    assert 'name="birthday"' in html and "data-rw-on-change" not in html


def test_disabled_date_picker_has_no_handler():
    assert "data-rw-on-" not in html_of(DatePicker("Start", disabled=True, on_change=lambda v: None))


# -- Combobox -------------------------------------------------------------------------------

CITIES = [("ber", "Berlin"), ("par", "Paris"), ("rom", "Rome")]


def test_combobox_follows_the_aria_pattern():
    html = html_of(Combobox("City", CITIES, value="par", help="Where"))
    assert 'role="combobox"' in html and 'aria-autocomplete="list"' in html and 'aria-expanded="false"' in html
    dom = dom_of(Combobox("City", CITIES, value="par"))
    box = label_target(dom, "City")
    assert box.attrs["role"] == "combobox"
    (listbox,) = dom.find_all("ul", role="listbox")
    assert box.attrs["aria-controls"] == listbox.attrs["id"]
    options = dom.find_all("li", role="option")
    assert len(options) == 3 and all(o.attrs["id"].startswith(listbox.attrs["id"][:-8]) for o in options)
    assert 'value="Paris"' in html and 'aria-selected="false"' in html and 'role="status"' in html
    assert "data-rw-combobox" in html and "aria-describedby" in html
    assert 'type="hidden"' in html and 'name="city"' in html and 'value="par"' in html


def test_combobox_loads_the_runtime_for_its_keyboard_support():
    assert "rw-manifest" in html_of(Combobox("City", CITIES))


def test_combobox_with_free_text_has_one_named_input_and_no_hidden_value():
    html = html_of(Combobox("Tag", ["a", "b"], allow_custom=True, value="zzz"))
    assert 'type="hidden"' not in html and 'name="tag"' in html and 'value="zzz"' in html


def test_static_combobox_is_bounded():
    with pytest.raises(ValueError, match="on_search"):
        Combobox("City", [str(i) for i in range(101)])
    assert Combobox("City", [str(i) for i in range(101)], max_options=101)


def test_server_loaded_combobox_shows_only_max_options():
    html = html_of(Combobox("City", [str(i) for i in range(500)], on_search=lambda q: None, max_options=20))
    assert html.count('role="option"') == 20 and 'data-rw-more="20"' in html and "data-rw-remote" in html


def test_combobox_label_of_a_value_that_is_not_listed():
    html = html_of(Combobox("City", [], value="ber", value_label="Berlin", on_search=lambda q: None))
    assert 'value="Berlin"' in html and 'data-label="Berlin"' in html


class CityPage(Page):
    city = State("")
    calls = State(0)

    def pick(self, value: str):
        self.city = value
        self.calls += 1

    def render(self):
        return [
            Combobox("City", CITIES, value=self.city, on_change=self.pick),
            Text(f"city={self.city}/{self.calls}"),
        ]


def test_combobox_choice_reaches_the_handler():
    page = open_page(CityPage)
    page.fire(combobox_handler(page), {"value": "rom"})
    assert "city=rom/1" in page.text
    page.fire(combobox_handler(page), {"value": ""})  # clearing is allowed when not required
    assert "city=/2" in page.text


def test_forged_combobox_value_is_refused_and_the_handler_does_not_run():
    page = open_page(CityPage)
    handler = combobox_handler(page)
    for forged in ("Berlin", "tokyo", "BER", "ber ", None, 3, ["ber"]):
        page.fire(handler, {"value": forged})
        assert "error" in page.last, forged
    page.fire(handler, {"value": "tokyo"})
    assert refused(page) == {"field": "city", "message": "Choose one of the listed options."}
    assert "city=/0" in page.text


def test_required_combobox_refuses_an_empty_choice():
    class Home(Page):
        def pick(self, value: str):
            raise AssertionError("must not run")

        def render(self):
            return Combobox("City", CITIES, required=True, on_change=self.pick)

    page = open_page(Home)
    page.fire(combobox_handler(page), {"value": ""})
    assert "error" in page.last


def test_combobox_with_free_text_takes_any_text_up_to_the_limit():
    class Home(Page):
        tag = State("")

        def set_tag(self, value: str):
            self.tag = value

        def render(self):
            return [
                Combobox("Tag", ["a"], allow_custom=True, max_length=5, on_change=self.set_tag),
                Text(f"tag={self.tag}"),
            ]

    page = open_page(Home)
    page.fire(handler_of(page, "input"), {"value": "brand"})
    assert "tag=brand" in page.text
    page.fire(handler_of(page, "input"), {"value": "too long"})
    assert "error" in page.last and "tag=brand" in page.text


class SearchPage(Page):
    results = State(factory=list)
    queries = State(factory=list)

    def search(self, text: str):
        self.queries = [*self.queries, text]
        self.results = [(str(i), f"{text}{i}") for i in range(200)]

    def render(self):
        return [Combobox("City", self.results, on_search=self.search, max_options=10), Text(f"q={self.queries}")]


def test_search_runs_on_the_server_and_its_result_set_is_bounded():
    page = open_page(SearchPage)
    page.fire(handler_of(page, "input", "input"), {"value": "ab"})
    assert "q=['ab']" in page.text
    assert len(page.dom.find_all("li", role="option")) == 10
    assert page.dom.find_all("li", role="option")[0].text == "ab0"


def test_search_text_over_the_limit_is_refused():
    page = open_page(SearchPage)
    page.fire(handler_of(page, "input", "input"), {"value": "x" * 201})
    assert "error" in page.last and "q=[]" in page.text


def test_only_listed_options_can_be_chosen_after_a_search():
    class Home(SearchPage):
        chosen = State("")

        def pick(self, value: str):
            self.chosen = value

        def render(self):
            return [
                Combobox("City", self.results, on_search=self.search, on_change=self.pick, max_options=10),
                Text(f"chosen={self.chosen}"),
            ]

    page = open_page(Home)
    page.fire(handler_of(page, "input", "input"), {"value": "ab"})
    change = combobox_handler(page)
    page.fire(change, {"value": "150"})  # in the result set, but past max_options
    assert "error" in page.last and "chosen=" in page.text
    page.fire(change, {"value": "3"})
    assert "chosen=3" in page.text


def test_combobox_inside_a_component_with_client_ops_does_not_clash():
    html = html_of(Combobox("City", CITIES, on_change=[js.set_text("x", "#a"), lambda v: None]))
    assert "data-rw-js-change" in html and "data-rw-on-change" in html


def test_disabled_combobox_has_no_handlers():
    html = html_of(Combobox("City", CITIES, disabled=True, on_change=lambda v: None, on_search=lambda q: None))
    assert "data-rw-on-" not in html and "disabled" in html


def test_components_in_a_component_class_render():
    class Home(Component):
        def render(self):
            return [RadioGroup("Plan", PLANS), DatePicker("Start"), Combobox("City", CITIES)]

    assert html_of(Home()).count("<label") == 3 + 2


# -- CheckboxGroup ---------------------------------------------------------------------------


def test_a_checkbox_group_is_a_labelled_fieldset_of_checkboxes():
    html = html_of(CheckboxGroup("Kinds", KINDS, value=["b"], help="Pick any", required=True))
    assert "<fieldset" in html and 'role="group"' in html and "data-rw-checks" in html
    assert "Kinds</legend>" in html
    assert html.count('type="checkbox"') == 3 and html.count('name="kinds"') == 3
    assert html.count("checked") == 1 and 'value="b"' in html
    assert 'aria-required="true"' in html and html.count(" required") == 3
    assert "Pick any" in html and "-help" in html


def test_a_checkbox_group_ids_and_labels_match():
    page = open_page(type("P", (Page,), {"render": lambda self: CheckboxGroup("Kinds", KINDS)}))
    boxes = page.dom.find_all("input", type="checkbox")
    labels = {el.attrs["for"]: el for el in page.dom.find_all("label") if el.attrs.get("for")}
    assert {b.attrs["id"] for b in boxes} == set(labels)
    assert [labels[b.attrs["id"]].text for b in boxes] == ["A", "B", "C"]


def test_a_checkbox_group_lays_its_options_out_by_columns_or_direction():
    stacked = html_of(CheckboxGroup("Kinds", KINDS))
    gridded = html_of(CheckboxGroup("Kinds", KINDS, columns=2))
    assert "grid-template-columns" not in stacked and "grid-template-columns:repeat(2,minmax(0,1fr))" in gridded
    assert "flex-direction:row" in html_of(CheckboxGroup("Kinds", KINDS, direction="horizontal"))


@pytest.mark.parametrize(
    "options",
    [[], ["a", "a"], [("", "None"), "b"]],
    ids=["empty", "repeated", "empty value"],
)
def test_a_checkbox_group_refuses_options_it_cannot_render(options):
    with pytest.raises(ValueError, match="CheckboxGroup needs"):
        CheckboxGroup("Kinds", options)


def test_a_checkbox_group_change_holds_the_whole_selection():
    class Home(Page):
        picked = State[list](factory=list)

        def render(self):
            return Column(CheckboxGroup("Kinds", KINDS, on_change=self.pick), Text(",".join(self.picked)))

        async def pick(self, values):
            self.picked = values

    page = open_page(Home)
    (fieldset,) = page.dom.find_all("fieldset")
    page.fire(fieldset.attrs["data-rw-on-change"], {"value": ["a", "c"]})
    assert "a,c" in page.text
    page.fire(fieldset.attrs["data-rw-on-change"], {"value": []})
    assert "a" not in page.text  # unticking everything empties the selection


def test_a_forged_checkbox_value_is_refused_with_a_field_error():
    class Home(Page):
        picked = State[list](factory=list)

        def render(self):
            return CheckboxGroup("Kinds", KINDS, on_change=self.pick)

        async def pick(self, values):
            self.picked = values

    page = open_page(Home)
    (fieldset,) = page.dom.find_all("fieldset")
    page.fire(fieldset.attrs["data-rw-on-change"], {"value": ["a", "forged"]}, check=False)
    error = page.last["error"]
    assert error["code"] == "validation_error" and error["details"][0]["field"] == "kinds"


def test_a_checkbox_group_binds_to_a_list_state():
    class Home(Page):
        picked = State[list](factory=list)

        def render(self):
            return CheckboxGroup("Kinds", KINDS, bind=self.bind("picked"))

    page = open_page(Home)
    (fieldset,) = page.dom.find_all("fieldset")
    page.fire(fieldset.attrs["data-rw-on-change"], {"value": ["b"]})
    (ticked,) = page.dom.find_all("input", value="b")
    assert "checked" in ticked.attrs
    (other,) = page.dom.find_all("input", value="a")
    assert "checked" not in other.attrs


def test_a_submit_sends_the_ticked_values_as_a_list_even_when_none_is_ticked():
    class Pick(BaseModel):
        kinds: list[str] = []

    class Home(Page):
        done = State("")

        def render(self):
            return Form(CheckboxGroup("Kinds", KINDS, value=["b"]), Text(self.done), on_submit=self.save)

        async def save(self, data: Pick):
            self.done = f"picked: [{','.join(data.kinds)}]"

    page = open_page(Home)
    page.submit({"kinds": ["a", "b"]})
    assert "picked: [a,b]" in page.text
    page.submit({"kinds": []})  # nothing ticked: an empty list, not a missing key
    assert "picked: []" in page.text


def test_a_single_checkbox_sends_the_value_it_is_given():
    assert 'value="postdoc"' in html_of(Checkbox("Postdocs", name="kinds", value="postdoc"))


class Plan(enum.Enum):
    free = "free"
    pro = "pro"


@pytest.mark.parametrize("control", [RadioGroup, Combobox])
def test_a_pickers_handler_is_called_as_any_other(control):
    got = []
    app = App()

    @app.page("/")
    class Home(Page):
        def nothing(self):
            got.append("called")

        def typed(self, plan: Plan):
            got.append(plan)

        def render(self):
            return Column(
                control("First", PLANS, on_change=self.nothing), control("Second", PLANS, on_change=self.typed)
            )

    with TestClient(app) as client:
        view = client.open("/")
        for registered in app.pages.values()[0].handlers.values():
            assert registered.event in ("change", "input", "combobox")
        for handler in list(app.pages.values()[0].handlers):
            view.fire(handler, {"value": "pro"})
    assert got == ["called", Plan.pro]


def test_a_checkbox_groups_and_a_dates_handler_are_called_as_any_other():
    got = []
    app = App()

    @app.page("/")
    class Home(Page):
        def kinds(self, kinds: list[Literal["a", "b", "c"]]):
            got.append(kinds)

        def day(self, day: datetime.date | None):
            got.append(day)

        def touched(self):
            got.append("touched")

        def render(self):
            return Column(
                CheckboxGroup("Kinds", KINDS, on_change=self.kinds),
                DatePicker("Day", on_change=self.day),
                DatePicker("Other", on_change=self.touched),
            )

    with TestClient(app) as client:
        view = client.open("/")
        kinds, day, other = list(app.pages.values()[0].handlers)
        view.fire(kinds, {"value": ["a", "c"]})
        view.fire(day, {"value": "2026-12-05"})
        view.fire(day, {"value": ""})
        view.fire(other, {"value": "2026-12-05"})
    assert got == [["a", "c"], datetime.date(2026, 12, 5), None, "touched"]
