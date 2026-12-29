"""Event lambdas in client components, in a real browser: a parameter with a default keeps the value it
captured, as on the server, and only a parameter without one receives the event's value."""

from collections.abc import Callable

import pytest

from rational import App, Button, Column, Page, State, Text, h
from rational.client import ClientComponent
from tests.browser._support import collect_errors, playwright, serve

pytestmark = pytest.mark.browser


class Picker(ClientComponent):
    items = State(factory=lambda: ["alpha", "beta", "gamma"])
    picked = State("none")
    done = State(factory=lambda: [False, False, False])

    def pick(self, index: int):
        self.picked = f"{index}:{self.items[index]}"

    def flip(self, index: int):
        self.done[index] = not self.done[index]

    def rename(self, index: int, text: str):
        self.items[index] = text

    def render(self):
        rows = [
            h("div",
              Button(f"Pick {item}", on_click=lambda i=i: self.pick(i)),
              h("input", type="checkbox", aria_label=f"Done {i}", checked=self.done[i],
                on_change=lambda i=i: self.flip(i)),
              h("input", aria_label=f"Name {i}", value=item, on_input=lambda text, i=i: self.rename(i, text)),
              key=i)
            for i, item in enumerate(self.items)
        ]  # fmt: skip
        flags = "".join("x" if d else "-" for d in self.done)
        return Column(*rows, Text(f"Picked {self.picked}"), Text(f"Done {flags}"), Text(f"Items {self.items}"))


class Loop(ClientComponent):
    """Handlers made in a for statement: its variables belong to the whole method, as in Python."""

    picked = State("none")

    def pick(self, name: str, index: int):
        self.picked = f"{index}:{name}"

    def render(self):
        buttons = []
        for index, item in enumerate(["red", "green", "blue"]):
            name = item.upper()
            buttons.append(Button(f"Loop {item}", on_click=lambda name=name, index=index: self.pick(name, index)))
        return Column(*buttons, Text(f"Looped {self.picked}"))


class Tag(ClientComponent):
    """Calls its callback with three values, and uses the same one as the handler of an event."""

    name: str
    saved: Callable

    def save(self):
        self.saved("a", "b", "c")

    def render(self):
        return Column(
            Button(f"Call {self.name}", on_click=self.save),
            h("input", aria_label=f"Type {self.name}", on_input=self.saved),
        )


class Tags(ClientComponent):
    got = State("nothing")

    def three(self, one, two="-", three="-"):
        self.got = f"{one} {two} {three}"

    def defaults(self, one="-", two="-", three="-"):
        self.got = f"{one} {two} {three}"

    def render(self):
        return Column(
            Tag(name="method", saved=self.three),
            Tag(name="defaults", saved=self.defaults),
            Tag(name="lambda", saved=lambda one, two="-", three="-": self.three(one, two, three)),
            Tag(name="captured", saved=lambda one="x", two="y", three="z": self.three(one, two, three)),
            Text(f"Got {self.got}"),
        )


@pytest.fixture(scope="module")
def url():
    app = App(secret_key="s" * 40)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Column(Picker(), Loop(), Tags())

    server, thread, address = serve(app)
    yield address
    server.should_exit = True
    thread.join(timeout=5)


def test_a_lambda_keeps_what_it_captured_and_takes_the_event_value_in_its_other_parameter(browser, url):
    page = browser.new_page()
    errors = collect_errors(page)
    page.goto(url)
    page.wait_for_load_state("networkidle")  # the component's module is loaded and hydrated
    page.get_by_role("button", name="Pick beta").click()
    playwright.expect(page.get_by_text("Picked 1:beta")).to_be_visible()
    page.get_by_label("Done 2").check()
    playwright.expect(page.get_by_text("Done --x")).to_be_visible()
    page.get_by_label("Name 0").fill("omega")
    playwright.expect(page.get_by_text("Items ['omega', 'beta', 'gamma']")).to_be_visible()
    assert not errors


def test_a_lambda_made_in_a_loop_keeps_the_values_of_its_own_turn(browser, url):
    page = browser.new_page()
    errors = collect_errors(page)
    page.goto(url)
    page.wait_for_load_state("networkidle")
    page.get_by_role("button", name="Loop red").click()
    playwright.expect(page.get_by_text("Looped 0:RED")).to_be_visible()
    page.get_by_role("button", name="Loop green").click()
    playwright.expect(page.get_by_text("Looped 1:GREEN")).to_be_visible()
    assert not errors


@pytest.mark.parametrize(
    ("name", "typed"),
    [("method", "hi - -"), ("defaults", "- - -"), ("lambda", "hi - -"), ("captured", "x y z")],
)
def test_a_callback_prop_gets_every_argument_of_a_call_and_an_event_by_its_own_rule(browser, url, name, typed):
    page = browser.new_page()
    errors = collect_errors(page)
    page.goto(url)
    page.wait_for_load_state("networkidle")
    page.get_by_role("button", name=f"Call {name}").click()
    playwright.expect(page.get_by_text("Got a b c")).to_be_visible()
    page.get_by_label(f"Type {name}").fill("hi")
    playwright.expect(page.get_by_text(f"Got {typed}")).to_be_visible()
    assert errors == []
    page.close()
