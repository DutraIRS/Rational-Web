"""File uploads in a real browser: progress, order, the browser's own refusals and the server's."""

import asyncio

import pytest

from rational import App, Button, Column, FieldError, FileInput, I18n, Page, State, Text
from rational.storage import LocalStorage, UploadedFile
from tests.browser._support import collect_errors, serve

pytestmark = pytest.mark.browser

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
HTML = b"<!DOCTYPE html><html><script>alert(1)</script></html>"

LISTEN = """() => {
    window.steps = [];
    document.addEventListener("rw:upload", (e) => {
        window.steps.push([e.detail.name, e.detail.status, e.detail.error && e.detail.error.code]);
    });
    window.marker = "still the same page";
}"""


def make_app(tmp_path, received, *, slow=False, i18n=None, **input_options):
    app = App(storage=LocalStorage(tmp_path / "files"), i18n=i18n, secret_key="k" * 40)

    @app.page("/")
    class Home(Page):
        names = State(())
        clicks = State(0)

        async def got(self, file: UploadedFile):
            if slow:
                await asyncio.sleep(0.6)
            if file.name == "reject.png":
                raise FieldError("photo", "Too small")
            received.append(file)
            self.names = (*self.names, f"{file.name}:{file.size}")

        def click(self):
            self.clicks += 1

        def render(self):
            return Column(
                *([Text("Clicked", id="note")] if self.clicks else []),  # a new child: the browser morphs the column
                FileInput("Photo", on_upload=self.got, **input_options),
                Text(", ".join(self.names) or "nothing yet", id="names"),
                Text(f"clicks={self.clicks}", id="clicks"),
                Button("Click", on_click=self.click),
            )

    return app


def png(name, size=None):
    """A PNG file for ``set_input_files``, padded to ``size`` bytes."""
    padding = b"\x00" * ((size or len(PNG)) - len(PNG))
    return {"name": name, "mimeType": "image/png", "buffer": PNG + padding}


class Browser:
    """A page of the app open in the browser, with the upload requests it sent and its script errors."""

    def __init__(self, browser, app, locale="en-US"):
        self.server, self.thread, url = serve(app)
        self.context = browser.new_context(locale=locale)
        self.page = self.context.new_page()
        self.errors = collect_errors(self.page)
        self.sent = []
        self.page.on("request", lambda r: self.sent.append(r.url) if "/_rational/upload" in r.url else None)
        self.page.goto(url)
        self.page.evaluate(LISTEN)

    def choose(self, *files):
        self.page.set_input_files("input[type=file]", files=list(files))

    def rows(self):
        return self.page.eval_on_selector_all(
            "[data-rw-upload-list] li", "rows => rows.map(r => [r.dataset.rwStatus, r.textContent.trim()])"
        )

    def close(self):
        self.context.close()
        self.server.should_exit = True
        self.thread.join(timeout=5)


@pytest.fixture
def received():
    return []


def test_a_chosen_file_is_uploaded_with_its_progress_and_ends_with_a_check_mark(browser, tmp_path, received):
    view = Browser(browser, make_app(tmp_path, received))
    try:
        view.choose(png("dot.png"))
        view.page.wait_for_function("document.getElementById('names').textContent === 'dot.png:108'")
        view.page.wait_for_selector("[data-rw-upload-list] li[data-rw-status=done]")
        assert view.page.eval_on_selector("[data-rw-upload-list] progress", "bar => bar.value") == 1
        steps = view.page.evaluate("window.steps")
        assert steps[0] == ["dot.png", "queued", None] and steps[-1] == ["dot.png", "done", None]
        assert {status for _, status, _ in steps} == {"queued", "uploading", "done"}
        assert [f.name for f in received] == ["dot.png"] and len(view.sent) == 1
        assert view.page.evaluate("window.marker") == "still the same page" and not view.errors
    finally:
        view.close()


def test_several_files_go_one_after_another_in_the_order_chosen(browser, tmp_path, received):
    view = Browser(browser, make_app(tmp_path, received, multiple=True))
    try:
        view.choose(png("a.png"), png("b.png", 200), png("c.png"))
        view.page.wait_for_function("document.getElementById('names').textContent.split(', ').length === 3")
        assert view.page.text_content("#names") == "a.png:108, b.png:200, c.png:108"
        assert [status for status, _ in view.rows()] == ["done", "done", "done"] and not view.errors
    finally:
        view.close()


def test_the_browser_refuses_a_file_too_large_or_of_another_type_without_sending_it(browser, tmp_path, received):
    view = Browser(browser, make_app(tmp_path, received, accept="image/png", max_size=1024, multiple=True))
    try:
        view.choose(png("big.png", 2000), {"name": "notes.txt", "mimeType": "text/plain", "buffer": b"hello"})
        view.page.wait_for_function("document.querySelectorAll('[data-rw-status=error]').length === 2")
        assert view.rows() == [
            ["error", "big.png  The file is too large (at most 1 KiB)"],
            ["error", "notes.txt  Files of type text/plain are not accepted"],
        ]
        assert view.page.evaluate("window.steps") == [
            ["big.png", "error", "too_large"],
            ["notes.txt", "error", "unsupported_type"],
        ]
        assert view.sent == [] and received == [] and not view.errors
        view.choose(png("small.png"))  # the next choice clears the finished lines
        view.page.wait_for_selector("[data-rw-upload-list] li[data-rw-status=done]")
        assert [text for _, text in view.rows()] == ["small.png"]
    finally:
        view.close()


def test_the_servers_refusals_show_on_the_files_line_and_the_field(browser, tmp_path, received):
    view = Browser(browser, make_app(tmp_path, received))
    try:
        view.choose({"name": "fake.png", "mimeType": "image/png", "buffer": HTML})
        view.page.wait_for_selector("[data-rw-upload-list] li[data-rw-status=error]")
        assert view.rows() == [["error", "fake.png  The file's content does not match its type"]]
        view.choose(png("reject.png"))  # the handler raises FieldError("photo", "Too small")
        view.page.wait_for_function(
            "document.querySelector('[data-rw-upload-list] li')?.textContent.includes('reject')"
        )
        view.page.wait_for_selector("[data-rw-upload-list] li[data-rw-status=error]")
        assert view.rows() == [["error", "reject.png  Too small"]]
        assert view.page.get_attribute("input[type=file]", "aria-invalid") == "true"
        assert view.page.text_content("[data-rw-error-for=photo]") == "Too small"
        files = tmp_path / "files"
        assert received == [] and (not files.exists() or not any(files.iterdir()))
    finally:
        view.close()


def test_a_click_during_an_upload_waits_for_it_and_both_land(browser, tmp_path, received):
    """Both go through one queue: sent at once, the click would carry an old revision and reload the page."""
    view = Browser(browser, make_app(tmp_path, received, slow=True))
    try:
        view.choose(png("slow.png"))
        view.page.wait_for_function("window.steps.some(s => s[1] === 'uploading')")
        view.page.get_by_role("button", name="Click").click()
        view.page.wait_for_function("document.getElementById('clicks').textContent === 'clicks=1'")
        assert view.page.text_content("#names") == "slow.png:108"
        assert view.page.evaluate("window.marker") == "still the same page" and not view.errors
    finally:
        view.close()


def test_a_page_that_renders_again_keeps_the_file_its_input_shows(browser, tmp_path, received):
    view = Browser(browser, make_app(tmp_path, received))
    try:
        view.choose(png("kept.png"))
        view.page.wait_for_selector("[data-rw-upload-list] li[data-rw-status=done]")
        view.page.get_by_role("button", name="Click").click()  # focus leaves the input; the column is morphed
        view.page.wait_for_selector("#note")
        assert view.page.eval_on_selector("input[type=file]", "input => input.files.length && input.files[0].name") == (
            "kept.png"
        )
    finally:
        view.close()


def test_the_browsers_refusals_are_in_the_visitors_language(browser, tmp_path, received):
    i18n = I18n({"en": {}, "pt": {"rw.upload.too_large": "Arquivo grande demais (no máximo {size})"}})
    view = Browser(browser, make_app(tmp_path, received, i18n=i18n, max_size=1024), locale="pt-BR")
    try:
        view.choose(png("big.png", 4096))
        view.page.wait_for_selector("[data-rw-upload-list] li[data-rw-status=error]")
        assert view.rows() == [["error", "big.png  Arquivo grande demais (no máximo 1 KiB)"]]
    finally:
        view.close()
