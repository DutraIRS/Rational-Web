"""What a visitor typed, ticked, opened or chose, while the server changes the page around it."""

import asyncio

import pytest
from pydantic import BaseModel

from rational import App, Button, Form, Input, Modal, ModelForm, Page, Select, State, Text, Textarea, h, js
from rational.errors import InvalidInput
from tests.browser._support import collect_errors, playwright, serve

pytestmark = pytest.mark.browser

VALUES = """() => ({
    title: document.querySelector('[name=title]').value, body: document.querySelector('[name=body]').value,
    size: document.querySelector('[name=size]').value, agree: document.querySelector('[name=agree]').checked,
})"""


BOOKED = []  # the seats, in the order the server got them


class Draft(Page):
    """A half-filled form, next to messages that arrive."""

    messages = State(factory=list)
    sizes = State(factory=lambda: ["s", "m", "l"])

    def more(self):
        self.messages = [*self.messages, "new"]  # another number of children: the whole component is morphed

    def shift(self):
        self.sizes = ["xs", *self.sizes]

    def send(self, form: dict):
        self.more()

    def render(self):
        return h(
            "main",
            [h("p", m, class_="message") for m in self.messages],
            Form(
                Input("Title", name="title"),
                Textarea("Body", name="body"),
                Select("Size", options=self.sizes, name="size", value="s"),
                h("label", h("input", type="checkbox", name="agree"), "I agree"),
                Button("Send", type="submit"),
                on_submit=self.send,
            ),
            Button("More", on_click=self.more),
            Button("Shift", on_click=self.shift),
        )


class Fields(Page):
    n = State(0)
    name = State("Ada")
    rows = State(factory=lambda: ["one", "two", "three"])

    def bump(self):
        self.n += 1

    def rename(self, value: str):
        self.name = value

    def clear(self):
        self.name = ""

    def drop(self):
        self.rows = self.rows[1:]

    def render(self):
        return h(
            "main",
            h("p", str(self.n), id="n"),
            h("input", id="hint", title=f"attempt {self.n}"),
            h("input", id="file", type="file", title=f"attempt {self.n}"),
            h("input", id="name", value=self.name, on_input=self.rename),
            Button("Bump", on_click=self.bump),
            Button("Clear", on_click=self.clear),
            Button("Drop", on_click=self.drop),
            h("ul", [h("li", h("input", type="checkbox", name="row"), row) for row in self.rows]),
        )


class Open(Page):
    items = State(factory=list)
    help = State(False)

    def add(self):
        self.items = [*self.items, h("p", "item", class_="item")]

    def toggle_help(self):
        self.help = not self.help

    def render(self):
        return h(
            "main",
            self.items,
            h("details", h("summary", "More"), "text", id="more"),
            h("details", h("summary", "Help"), "text", id="help", open=self.help),
            Button("New", on_click=js.open_dialog("#dialog")),
            Button("Help", on_click=self.toggle_help),
            Button("Add outside", on_click=self.add),
            Modal(Button("Save", on_click=self.add), id="dialog", title="New item"),
        )


class Book(Page):
    done = State(0)

    async def book(self, form: dict):
        await asyncio.sleep(0.3)
        BOOKED.append(form["seat"])
        self.done += 1

    async def fail(self):
        await asyncio.sleep(0.1)
        raise InvalidInput("no")

    def render(self):
        return h(
            "main",
            Form(Input("Seat", name="seat"), Button("Book", type="submit"), on_submit=self.book),
            Text(f"done={self.done}", id="done"),
            Button("Guess", on_click=[js.optimistic(js.set_value("guess", "[name=seat]")), self.fail]),
        )


class Prefs(BaseModel):
    newsletter: bool = True


class OptOut(Page):
    saved = State("")

    def save(self, data: Prefs):
        self.saved = f"newsletter={data.newsletter}"

    def render(self):
        return h("main", ModelForm(Prefs, on_submit=self.save, submit_label="Save"), Text(self.saved, id="saved"))


def make_app():
    app = App()
    pages = {"/draft": Draft, "/fields": Fields, "/open": Open, "/book": Book, "/prefs": OptOut}
    for path, page in pages.items():
        app.page(path)(page)
    return app


@pytest.fixture(scope="module")
def site():
    server, thread, url = serve(make_app())
    yield url
    server.should_exit = True
    thread.join(timeout=5)


def opened(browser, url):
    page = browser.new_page()
    errors = collect_errors(page)
    page.goto(url)
    return page, errors


def click(page, name):
    page.get_by_role("button", name=name, exact=True).click()


def fill_draft(page):
    page.get_by_label("Title").fill("My title")
    page.get_by_label("Body").fill("half a page")
    page.get_by_label("Size").select_option("m")
    page.get_by_label("I agree").check()


def test_a_message_that_arrives_does_not_empty_a_half_filled_form(browser, site):
    page, errors = opened(browser, site + "/draft")
    fill_draft(page)
    typed = page.evaluate(VALUES)
    click(page, "More")
    playwright.expect(page.locator(".message")).to_have_count(1)
    assert page.evaluate(VALUES) == typed == {"title": "My title", "body": "half a page", "size": "m", "agree": True}
    click(page, "Shift")  # the options move around the choice
    playwright.expect(page.locator("option")).to_have_count(4)
    assert page.evaluate(VALUES) == typed
    assert errors == []


def test_a_submitted_form_shows_what_the_server_renders(browser, site):
    page, errors = opened(browser, site + "/draft")
    fill_draft(page)
    click(page, "Send")
    playwright.expect(page.locator(".message")).to_have_count(1)
    assert page.evaluate(VALUES) == {"title": "", "body": "", "size": "s", "agree": False}
    assert errors == []


def test_a_change_to_another_attribute_leaves_the_text_and_the_file(browser, site):
    page, errors = opened(browser, site + "/fields")
    page.locator("#hint").fill("typed")
    page.locator("#file").set_input_files({"name": "a.txt", "mimeType": "text/plain", "buffer": b"a"})
    click(page, "Bump")
    playwright.expect(page.locator("#hint")).to_have_attribute("title", "attempt 1")
    assert page.locator("#hint").input_value() == "typed"
    assert page.evaluate("document.querySelector('#file').files.length") == 1
    assert errors == []


def test_the_servers_new_value_wins_even_after_it_was_held_back_during_typing(browser, site):
    page, errors = opened(browser, site + "/fields")
    field = page.locator("#name")
    field.click()
    field.press_sequentially(" L")
    playwright.expect(page.locator("#n")).to_have_text("0")
    page.wait_for_timeout(300)  # the server has the text, and its reply left the focused field alone
    click(page, "Clear")
    playwright.expect(field).to_have_value("")
    assert errors == []


def test_a_tick_does_not_move_to_another_row_of_a_list_without_keys(browser, site):
    page, errors = opened(browser, site + "/fields")
    page.locator("li input").nth(0).check()
    click(page, "Drop")
    playwright.expect(page.locator("li")).to_have_count(2)
    assert page.locator("li input:checked").count() == 0
    assert errors == []


def test_a_modal_stays_usable_when_its_component_is_drawn_again(browser, site):
    page, errors = opened(browser, site + "/open")
    click(page, "New")
    click(page, "Save")
    playwright.expect(page.locator(".item")).to_have_count(1)
    assert page.evaluate("(d => d.open && d.matches(':modal'))(document.querySelector('#dialog'))")
    page.keyboard.press("Escape")
    click(page, "Add outside")  # the page behind it is no longer blocked
    playwright.expect(page.locator(".item")).to_have_count(2)
    assert errors == []


def test_an_opened_section_stays_open_until_the_server_says_otherwise(browser, site):
    page, errors = opened(browser, site + "/open")
    page.locator("#more summary").click()
    page.locator("#help summary").click()
    click(page, "Add outside")
    playwright.expect(page.locator(".item")).to_have_count(1)
    assert page.evaluate("[document.querySelector('#more').open, document.querySelector('#help').open]") == [True, True]
    click(page, "Help")  # False to True: open already
    click(page, "Help")  # and back
    playwright.expect(page.locator("#help")).not_to_have_attribute("open", "")
    assert page.evaluate("document.querySelector('#more').open")
    assert errors == []


def test_a_double_click_on_submit_books_once(browser, site):
    BOOKED.clear()
    page, errors = opened(browser, site + "/book")
    page.get_by_label("Seat").fill("12A")
    page.get_by_role("button", name="Book").dblclick()
    playwright.expect(page.locator("#done")).to_have_text("done=1")
    page.get_by_label("Seat").fill("12B")
    click(page, "Book")
    page.get_by_label("Seat").fill("12C")  # another value is another booking, however soon
    click(page, "Book")
    playwright.expect(page.locator("#done")).to_have_text("done=3")
    assert BOOKED == ["12A", "12B", "12C"]
    assert errors == []


def test_an_optimistic_value_is_taken_back_when_the_event_fails(browser, site):
    page, _ = opened(browser, site + "/book")
    click(page, "Guess")
    playwright.expect(page.get_by_label("Seat")).to_have_value("guess")
    playwright.expect(page.get_by_label("Seat")).to_have_value("")


def test_a_box_that_starts_ticked_can_be_unticked(browser, site):
    page, errors = opened(browser, f"{site}/prefs")
    box, save = page.get_by_label("Newsletter"), page.get_by_role("button", name="Save")
    playwright.expect(box).to_be_checked()
    save.click()
    playwright.expect(page.locator("#saved")).to_have_text("newsletter=True")
    box.uncheck()
    save.click()
    playwright.expect(page.locator("#saved")).to_have_text("newsletter=False")
    assert errors == []
    page.close()
