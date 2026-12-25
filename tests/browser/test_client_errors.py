"""An error in a client component reaches the page as ``rw:error``, whoever called the function that failed (#61)."""

import pytest

from rational import App, Button, Main, Page, State, Text, h
from rational.client import ClientComponent, JSValue, browser, js_module
from tests.browser._support import playwright, serve

pytestmark = pytest.mark.browser

LIBRARY = """
export const seen = [];
export function chart(options) {  // calls back as a map or chart library does, and notes what it gets
  window.pick = async (value) => {
    try { seen.push(`result ${await options.onSelect(value)}`); } catch (e) { seen.push(`error ${e.name}`); }
    document.body.dataset.seen = seen.join();
  };
}
export async function through(callback) { return await callback("through"); }
"""


library = js_module("/static/library.js")


class Demo(ClientComponent):
    caught = State("")
    pings = State(0)

    async def hydrated(self):
        browser.document.addEventListener("ping", self.fail)
        browser.document.addEventListener("pong", lambda event: self.fail())
        browser.document.addEventListener("now", self.fail_at_once)
        browser.document.onvisibilitychange = lambda event: self.fail()
        browser.document.addEventListener("count", self.count)
        lib = await library.load()
        lib.chart(onSelect=self.selected)
        browser.document.body.dataset.ready = "yes"

    async def fail(self):
        raise ValueError("it failed")

    def fail_at_once(self):
        raise KeyError("at once")

    async def selected(self, value: str):
        if value == "bad":
            raise ValueError("not this one")
        return value + "!"

    def count(self, event: JSValue):
        self.pings += 1
        browser.document.removeEventListener("count", self.count)

    async def catch(self):
        """Python calls the method through a variable: the error is this method's to handle."""
        method = self.fail
        try:
            await method()
        except ValueError as error:
            self.caught = f"caught {error}"

    async def through(self):
        lib = await library.load()
        await lib.through(self.fail)

    def render(self):
        return h(
            "div",
            Button("Fail", on_click=self.fail),
            Button("Catch", on_click=self.catch),
            Button("Through", on_click=self.through),
            Text(self.caught, id="caught"),
            Text(str(self.pings), id="pings"),
        )


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    files = tmp_path_factory.mktemp("files")
    (files / "library.js").write_text(LIBRARY, encoding="utf-8")
    app = App()
    app.static("/static", str(files))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Main(Demo())

    server, thread, url = serve(app)
    yield url
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def page(browser, url):
    page = browser.new_page()
    page.add_init_script("window.heard = []; addEventListener('rw:error', (e) => heard.push(e.detail.message));")
    page.goto(url)
    page.wait_for_selector("body[data-ready]")
    yield page
    page.close()


def heard(page):
    page.wait_for_timeout(100)  # long enough for a second report of the same error, which would be wrong
    return page.evaluate("heard.splice(0)")


def test_an_error_is_reported_whoever_called(page):
    page.get_by_role("button", name="Fail").click()
    assert heard(page) == ["it failed"]
    for event, message in (
        ("ping", "it failed"),
        ("pong", "it failed"),
        ("visibilitychange", "it failed"),
        ("now", "at once"),
    ):
        page.evaluate("(name) => document.dispatchEvent(new Event(name))", event)
        assert heard(page) == [message], event


def test_a_script_gets_the_result_or_the_error(page):
    page.evaluate("pick('ok')")
    playwright.expect(page.locator("body")).to_have_attribute("data-seen", "result ok!")
    assert heard(page) == []
    page.evaluate("pick('bad')")
    playwright.expect(page.locator("body")).to_have_attribute("data-seen", "result ok!,error ValueError")
    assert heard(page) == ["not this one"]


def test_python_code_handles_its_own_errors(page):
    page.get_by_role("button", name="Catch").click()
    playwright.expect(page.locator("#caught")).to_have_text("caught it failed")
    assert heard(page) == []


def test_an_error_that_passes_through_a_script_is_reported_once(page):
    page.get_by_role("button", name="Through").click()
    assert heard(page) == ["it failed"]
    page.get_by_role("button", name="Through").click()
    assert heard(page) == ["it failed"]


def test_a_method_can_be_removed_as_a_listener(page):
    for _ in range(3):
        page.evaluate("document.dispatchEvent(new Event('count'))")
    playwright.expect(page.locator("#pings")).to_have_text("1")
