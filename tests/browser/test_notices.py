"""What a visitor sees when an event fails: a notice, unless the page already says it or has its own way."""

import asyncio

import pytest

from rational import App, Button, FieldError, FileInput, Form, Input, Modal, Page, Stack, State, Text
from rational.bots import limit
from rational.storage import LocalStorage
from rational.uploads import UploadedFile
from tests.browser._support import playwright, serve

pytestmark = pytest.mark.browser

NOTICE = "[data-rw-notice]"


def make_app(**options):
    app = App(**options)

    @app.page("/")
    class Home(Page):
        n = State(0)

        def fail(self):
            raise RuntimeError("secret detail")

        def work(self):
            self.n += 1

        @limit("1/hour")
        def once(self):
            self.n += 1

        def save(self, form: dict):
            raise FieldError("email", "Taken")

        def uploaded(self, file: UploadedFile):
            raise RuntimeError("secret detail")

        def render(self):
            return Stack(
                Text(f"n={self.n}", id="n"),
                Button("Fail", on_click=self.fail),
                Button("Work", on_click=self.work),
                Button("Once", on_click=self.once),
                Form(Input("Email", name="email"), Button("Save", type="submit"), on_submit=self.save),
                FileInput("Photo", name="photo", on_upload=self.uploaded),
                Modal(
                    Text(f"n={self.n}", id="inside"),
                    Button("Fail in here", on_click=self.fail),
                    Button("Count in here", on_click=self.work),
                    id="ask",
                    title="Ask",
                ),
            )

    return app


def make_list():
    app = App()

    @app.page("/")
    class Rows(Page):
        rows = State(factory=lambda: [1, 2, 3])

        async def remove(self, row: int):
            await asyncio.sleep(0.3)  # both clicks of a double click are sent before the answer
            self.rows = [r for r in self.rows if r != row]

        def render(self):
            return Stack(*[Button(f"Delete {r}", on_click=lambda r=r: self.remove(r), key=r) for r in self.rows])

    return app


@pytest.fixture(scope="module")
def storage(tmp_path_factory):
    return LocalStorage(tmp_path_factory.mktemp("uploads"))


@pytest.fixture(scope="module")
def url(storage):
    server, thread, url = serve(make_app(debug=False, csp=True, secret_key="k" * 40, storage=storage))
    yield url
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def page(browser, url):
    context = browser.new_context(locale="en-US")
    context.set_default_timeout(5000)
    page = context.new_page()
    page.goto(url)
    yield page
    context.close()


def press(page, name):
    page.get_by_role("button", name=name, exact=True).click()


def test_a_handler_that_fails_says_so_until_something_works(page):
    press(page, "Fail")
    notice = page.get_by_role("alert").filter(has_text="Something went wrong")
    notice.wait_for()
    assert "secret" not in page.content()
    box, view = notice.bounding_box(), page.viewport_size
    assert box["y"] + box["height"] <= view["height"] and box["y"] > view["height"] / 2  # in sight, under the CSP
    press(page, "Fail")
    page.wait_for_timeout(300)
    assert page.locator(NOTICE).count() == 1  # not a pile of them
    press(page, "Work")
    page.locator(NOTICE).wait_for(state="detached")
    press(page, "Fail")
    page.locator(NOTICE).click()
    assert page.locator(NOTICE).count() == 0


def test_a_rate_limit_says_when_to_try_again(page):
    press(page, "Once")
    page.locator("#n").filter(has_text="n=1").wait_for()
    press(page, "Once")
    page.locator(NOTICE).filter(has_text="Too many requests; try again in").wait_for()


def test_a_lost_connection_is_told(page):
    page.route("**/_rational/event", lambda route: route.abort())
    press(page, "Work")
    page.locator(NOTICE).filter(has_text="Could not reach the server").wait_for()


def test_what_the_page_already_shows_is_not_said_twice(page):
    press(page, "Save")
    page.get_by_text("Taken").wait_for()
    page.set_input_files("input[type=file]", {"name": "a.txt", "mimeType": "text/plain", "buffer": b"x"})
    page.get_by_text("Something went wrong").wait_for()  # on the file's own line
    page.wait_for_timeout(400)
    assert page.locator(NOTICE).count() == 0


@pytest.mark.parametrize("event", ["rw:error", "rw:offline"])
def test_a_page_can_show_it_in_its_own_way(page, event):
    page.evaluate(
        "(type) => document.addEventListener(type, (e) => { e.preventDefault(); document.body.dataset.told = 1; })",
        event,
    )
    if event == "rw:offline":
        page.route("**/_rational/event", lambda route: route.abort())
    press(page, "Fail")
    page.locator("body[data-told]").wait_for()
    page.wait_for_timeout(500)
    assert page.locator(NOTICE).count() == 0


def test_inside_an_open_dialog_it_is_shown_there(page):
    page.evaluate("document.querySelector('dialog').showModal()")
    press(page, "Fail in here")
    page.locator(f"dialog[open] {NOTICE}").wait_for()  # over the backdrop, and announced
    press(page, "Count in here")  # the answer patches the dialog that holds the notice
    page.locator("dialog #inside").filter(has_text="n=1").wait_for()
    assert page.locator(NOTICE).count() == 0 and page.locator("dialog[open]").count() == 1


def test_in_dev_the_overlay_tells_it(browser, storage):
    server, thread, url = serve(make_app(debug=True, storage=storage))
    try:
        page = browser.new_page()
        page.goto(url)
        press(page, "Fail")
        page.locator("#rw-dev-overlay").filter(has_text="secret detail").wait_for()
        assert page.locator(NOTICE).count() == 0
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_a_double_click_on_delete_is_nothing_to_report(browser):
    server, thread, url = serve(make_list())
    page = browser.new_page()
    try:
        page.goto(url)
        page.wait_for_function("window.rational !== undefined")
        page.get_by_role("button", name="Delete 1").dblclick()
        playwright.expect(page.get_by_role("button")).to_have_count(2)
        page.wait_for_function("!document.documentElement.hasAttribute('data-rw-busy')")  # the second was answered too
        assert page.get_by_role("button").all_inner_texts() == ["Delete 2", "Delete 3"]
        assert page.locator(NOTICE).count() == 0
        # A click for something that went away in the meantime does say so.
        page.evaluate(
            "const b = document.querySelector('button'); b.dataset.rwOnClick = b.dataset.rwOnClick.replace('-2', '-9')"
        )
        page.get_by_role("button", name="Delete 2").click()
        playwright.expect(page.locator(NOTICE)).to_contain_text("changed")
    finally:
        page.close()
        server.should_exit = True
        thread.join(timeout=5)
