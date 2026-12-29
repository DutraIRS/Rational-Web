"""Client components in a real browser: compiled Python runs locally, with no round trips."""

import time

import pytest

from rational import App, Button, ClientComponent, Column, Page, State, Text
from tests.browser._support import collect_errors, playwright, serve
from tests.clientapp import ISLAND_ERRORS, SERVER_TEXTS, TEXTS, assert_same, make_app

pytestmark = pytest.mark.browser


@pytest.fixture
def live():
    server, thread, url = serve(make_app())
    yield url
    server.should_exit = True
    thread.join(timeout=5)


def test_client_components_run_in_the_browser(browser, live):
    page = browser.new_page()
    errors = collect_errors(page)
    events = []
    page.on("request", lambda r: events.append(r.url) if "/_rational/event" in r.url else None)
    page.goto(live)
    page.wait_for_function("Array.from(document.querySelectorAll('rw-island')).every((el) => el.__rw)")

    page.get_by_role("button", name="First plus").click()
    page.get_by_role("button", name="First plus").click()
    page.get_by_text("First: 2").wait_for()

    page.get_by_label("Say").press_sequentially("hi", delay=20)
    page.get_by_text("You said: HI").wait_for()
    assert events == []  # everything so far ran in the browser

    page.get_by_role("button", name="Rename").click()  # a server event changes the island's prop...
    page.get_by_text("Second: 2").wait_for()  # ...and the island keeps its own state
    assert len(events) == 1
    playwright.expect(page.get_by_label("Say")).to_have_value("hi")
    assert errors == []


def test_compiled_code_matches_python(browser, live):
    page = browser.new_page()
    errors = collect_errors(page)
    page.add_init_script(ISLAND_ERRORS)
    page.goto(live + "/semantics?n=7")
    page.wait_for_function("document.querySelector('rw-island').__rw")
    python_7 = page.evaluate(SERVER_TEXTS, live + "/semantics?n=7")
    assert len(python_7) > 80
    assert_same(python_7, page.evaluate(TEXTS))  # hydration rendered exactly what the server did

    # Now the browser alone computes every value for another input; the server computes the same page.
    python_8 = page.evaluate(SERVER_TEXTS, live + "/semantics?n=8")
    page.evaluate("document.querySelector('rw-island').__rw.s.n = 8")
    page.wait_for_function(f"document.querySelectorAll('rw-island p')[0].textContent === {python_8[0]!r}")
    assert_same(python_8, page.evaluate(TEXTS))
    assert python_8 != python_7
    assert page.evaluate("window.__rw_errors") == [] and errors == []


def test_remote_calls_nested_components_and_server_children(browser, live):
    page = browser.new_page()
    errors = collect_errors(page)
    page.add_init_script(ISLAND_ERRORS)
    events = []
    page.on("request", lambda r: events.append(r.url) if "/_rational/event" in r.url else None)
    page.goto(live + "/todos")
    page.wait_for_function("document.querySelector('rw-island').__rw")

    page.get_by_role("button", name="Add").click()  # empty: the service refuses, as a RemoteError
    page.get_by_text("Error: Write something first").wait_for()

    page.get_by_label("New todo").fill("buy milk")
    page.get_by_role("button", name="Add").click()
    page.get_by_text("Added Buy Milk (7 letters)").wait_for()  # two remote calls and a sleep, all awaited
    playwright.expect(page.get_by_label("New todo")).to_have_value("")
    page.get_by_label("New todo").fill("call mom")
    page.get_by_role("button", name="Add").click()
    page.get_by_text("Added Call Mom (7 letters)").wait_for()

    page.get_by_role("checkbox", name="Buy Milk").check()  # a nested client component keeps its own state
    page.get_by_role("button", name="Remove Call Mom").click()  # a callback prop runs the parent's method
    playwright.expect(page.get_by_role("checkbox", name="Call Mom")).to_have_count(0)
    playwright.expect(page.get_by_role("checkbox", name="Buy Milk")).to_be_checked()

    page.get_by_role("button", name="Server clicks: 0").click()  # a server component inside the island
    page.get_by_text("Server clicks: 1").wait_for()
    assert len(events) == 1  # only that click went to the server
    playwright.expect(page.get_by_role("checkbox", name="Buy Milk")).to_be_checked()  # island state survived
    assert page.evaluate("window.__rw_errors") == []
    assert [e for e in errors if "status of 400" not in e] == [], errors  # the refused add is the only 400


def test_client_components_on_cached_pages_fetch_a_token_for_remote_calls(browser, live):
    page = browser.new_page()
    errors = collect_errors(page)
    page.goto(live + "/todos")  # an interactive page: the visitor now has a session (and a token)
    page.wait_for_function("document.querySelector('rw-island').__rw")
    token_requests = []
    page.on("request", lambda r: token_requests.append(r.url) if r.url.endswith("/_rational/csrf") else None)
    response = page.goto(live + "/cached-todos")
    assert response.headers["cache-control"] == "public, max-age=60"
    assert page.evaluate("JSON.parse(document.getElementById('rw-manifest').textContent).csrf") is None
    page.wait_for_function("document.querySelector('rw-island').__rw")

    page.get_by_label("New todo").fill("tea")
    page.get_by_role("button", name="Add").click()  # refused for CSRF, token fetched, call retried
    page.get_by_text("Added Tea (3 letters)").wait_for()
    page.get_by_label("New todo").fill("jam")
    page.get_by_role("button", name="Add").click()
    page.get_by_text("Added Jam (3 letters)").wait_for()
    assert len(token_requests) == 1  # fetched once, then kept
    assert [e for e in errors if "status of 403" not in e] == [], errors  # the first, refused call


def test_binding_computed_values_and_watchers_in_the_browser(browser, live):
    page = browser.new_page()
    errors = collect_errors(page)
    page.add_init_script(ISLAND_ERRORS)
    events = []
    page.on("request", lambda r: events.append(r.url) if "/_rational/event" in r.url else None)
    page.goto(live + "/signup")
    page.wait_for_function("document.querySelector('rw-island').__rw")
    page.get_by_text("Hi There (0)").wait_for()
    page.get_by_label("Your name").press_sequentially("ada lovelace", delay=10)
    page.get_by_text("Hi Ada Lovelace (0)").wait_for()
    page.get_by_label("Your age").fill("36")
    page.get_by_text("Hi Ada Lovelace (36)").wait_for()
    page.get_by_text("Changes: 0->36").wait_for()
    assert events == [] and page.evaluate("window.__rw_errors") == [] and errors == []


def test_a_loop_stops_once_its_component_leaves_the_page_even_if_it_catches_errors(browser, live):
    page = browser.new_page()
    output = []
    page.on("console", lambda m: output.append(m.text) if m.text in ("tick", "caught") else None)
    page.goto(live + "/ticker")
    page.wait_for_function("document.querySelector('rw-island').__rw")
    deadline = time.time() + 5  # the first tick, however busy the machine is
    while "tick" not in output and time.time() < deadline:
        page.wait_for_timeout(25)
    assert "tick" in output
    page.get_by_role("button", name="Stop ticking").click()  # a server event removes the component
    page.get_by_text("Stopped").wait_for()
    page.wait_for_timeout(100)
    seen = len(output)
    page.wait_for_timeout(300)
    assert len(output) == seen and "caught" not in output  # except Exception does not catch the stop


def test_a_loop_of_remote_calls_stops_once_its_component_leaves_the_page(browser, live):
    page = browser.new_page()
    calls = []
    page.on("request", lambda r: calls.append(r.url) if "/letters" in r.url else None)
    page.goto(live + "/poller")
    page.wait_for_function("document.querySelector('rw-island').__rw")
    deadline = time.time() + 5
    while len(calls) < 2 and time.time() < deadline:
        page.wait_for_timeout(25)
    assert len(calls) >= 2
    page.get_by_role("button", name="Stop polling").click()
    page.get_by_text("Stopped").wait_for()
    page.wait_for_timeout(200)  # a call already on its way may finish
    seen = len(calls)
    page.wait_for_timeout(400)
    assert len(calls) == seen  # it went on asking the server for as long as the tab was open


def test_a_client_component_swapped_for_another_kind_is_replaced(browser, live):
    page = browser.new_page()
    errors = collect_errors(page)
    page.add_init_script(ISLAND_ERRORS)
    page.goto(live + "/swap")
    page.wait_for_function("Array.from(document.querySelectorAll('rw-island')).every((el) => el.__rw)")

    page.get_by_role("button", name="Swap", exact=True).click()  # the server swaps Counter for Echo
    page.get_by_label("Say").wait_for()
    page.wait_for_function("Array.from(document.querySelectorAll('rw-island')).every((el) => el.__rw)")
    page.get_by_label("Say").press_sequentially("yo", delay=20)
    page.get_by_text("You said: YO").wait_for()
    page.get_by_role("button", name="Swap", exact=True).click()
    page.get_by_role("button", name="Swapped plus").click()
    page.get_by_text("Swapped: 1").wait_for()

    page.get_by_role("button", name="Client swap").click()  # a client parent swaps Counter for Slow...
    page.get_by_text("Slow loading").wait_for()
    page.get_by_role("button", name="Client swap").click()  # ...and back, while Slow's mount() still sleeps
    page.wait_for_timeout(400)  # Slow's mount() wakes up after its component has gone
    page.get_by_role("button", name="Quick plus").click()
    page.get_by_text("Quick: 1").wait_for()
    assert page.evaluate("window.__rw_errors") == [] and errors == []


def test_client_components_hear_pointer_hover_key_and_drag_events_with_their_data(browser, live):
    page = browser.new_page()
    errors = collect_errors(page)
    sent = []
    page.on("request", lambda r: sent.append(r.url) if "/_rational/event" in r.url else None)
    page.goto(live + "/gestures")
    page.wait_for_function("Array.from(document.querySelectorAll('rw-island')).every((el) => el.__rw)")
    note, over = page.locator("#note"), page.locator("#over")

    page.locator("#press-pad").hover()
    playwright.expect(over).to_have_text("over=True")
    page.mouse.down()
    playwright.expect(note).to_have_text("pressed with mouse button 0")
    page.mouse.up()
    page.mouse.move(0, 0)
    playwright.expect(over).to_have_text("over=False")

    page.locator("#type-here").press("a")
    playwright.expect(note).to_have_text("released a")

    page.locator("#card").focus()
    page.keyboard.press("Space")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    playwright.expect(note).to_have_text("dropped card keyboard=True")
    assert sent == []  # every handler ran in the browser
    assert errors == []
    page.close()


class Tag(ClientComponent):
    label: str = "base"
    options: dict[str, list[int]] = {"sizes": [1, 2]}
    note: str | None = None

    def render(self):
        return Text(f"tag {self.label} {self.options['sizes'][1]} {self.note is None}")


class SaleTag(Tag):
    label = "sale"


class Tags(ClientComponent):
    more = State(False)

    def add(self):
        self.more = True

    def render(self):
        return Column(
            Button("More", on_click=self.add), Tag(), Column(SaleTag(), Tag(label="given")) if self.more else None
        )


def test_a_component_made_in_the_browser_has_the_defaults_of_its_props(browser):
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Tags()

    server, thread, url = serve(app)
    try:
        page = browser.new_page()
        errors = collect_errors(page)
        page.goto(url)
        page.wait_for_function("Array.from(document.querySelectorAll('rw-island')).every((el) => el.__rw)")
        tags = page.get_by_text("tag ")
        playwright.expect(tags).to_have_text(["tag base 2 True"])
        page.get_by_role("button", name="More").click()
        playwright.expect(tags).to_have_text(["tag base 2 True", "tag sale 2 True", "tag given 2 True"])
        assert errors == []
    finally:
        server.should_exit = True
        thread.join(timeout=5)
