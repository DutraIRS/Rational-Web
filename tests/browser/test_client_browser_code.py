"""Client code that reaches the browser, in a real one: a canvas through a Ref, localStorage, and
JavaScript modules from the app and from another site (a stand-in CDN), under the page's CSP."""

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.staticfiles import StaticFiles

from rational import App, Button, Column, Page, State, Text, h
from rational.client import ClientComponent, Ref, browser, js_module, new, npm
from tests.browser._support import collect_errors, serve

pytestmark = pytest.mark.browser

FAKE_CONFETTI = (
    "export default function confetti(options) { document.body.dataset.confetti = JSON.stringify(options); }\n"
)
CHART = "export function draw(canvas, n) { canvas.dataset.drawn = String(n); return `drawn ${n}`; }\n"
RED = "() => Array.from(document.querySelector('canvas').getContext('2d').getImageData(1, 1, 1, 1).data)"


def start(app):
    server, thread, url = serve(app)
    return url, lambda: (setattr(server, "should_exit", True), thread.join(timeout=5))


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    files = tmp_path_factory.mktemp("files")
    (files / "chart.js").write_text(CHART, encoding="utf-8")
    package = files / "npm" / "fake-confetti@1.0.0"
    package.mkdir(parents=True)
    (package / "index.js").write_text(FAKE_CONFETTI, encoding="utf-8")
    # Another origin, as a CDN is: module scripts from it need CORS, and the page's CSP must allow it.
    cdn = Starlette(
        routes=[],
        middleware=[Middleware(CORSMiddleware, allow_origins=["*"])],
    )
    cdn.mount("/", StaticFiles(directory=files))
    cdn_url, stop_cdn = start(cdn)
    confetti = npm("fake-confetti@1.0.0/index.js", cdn=cdn_url + "/npm/")
    chart = js_module("/static/chart.js")

    class Inner(ClientComponent):
        box = Ref()  # the same name as Lab's: Lab's self.box is still its own

        def render(self):
            return h("div", "inner", ref=self.box, id="inner-box")

    class Lab(ClientComponent):
        canvas = Ref()
        box = Ref()
        note = State("")
        status = State("")

        def hydrated(self):
            ctx = self.canvas.current.getContext("2d")
            ctx.fillStyle = "rgb(255, 0, 0)"
            ctx.fillRect(0, 0, 10, 10)
            self.note = str(browser.localStorage.getItem("note") or "empty")
            self.status = f"year {new(browser.Date).getFullYear() > 2000}"

        def save(self):
            browser.localStorage.setItem("note", "kept")
            self.note = "saved"

        async def load_modules(self):
            lib = await confetti.load()
            lib.default(particleCount=3)
            mod = await chart.load()
            self.box.current.innerHTML = "<b>chart</b>"  # as a chart library fills the element it is given
            self.status = mod.draw(self.canvas.current, len(self.note))

        def render(self):
            return Column(
                Inner(),
                h("canvas", ref=self.canvas, width=20, height=20),
                h("div", ref=self.box, id="lab-box", aria_busy=None if self.status.startswith("drawn") else "true"),
                Text(f"Note: {self.note}"),
                Text(f"Status: {self.status}"),
                Button("Save", on_click=self.save),
                Button("Load", on_click=self.load_modules),
            )

    app = App(csp=True, secret_key="k" * 32)
    app.static("/static", str(files))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Lab()

    url, stop = start(app)
    yield url, cdn_url
    stop()
    stop_cdn()


def test_a_ref_reaches_the_element_and_browser_reaches_the_page(browser, site):
    url, _ = site
    context = browser.new_context()
    page = context.new_page()
    errors = collect_errors(page)
    page.goto(url)
    page.get_by_text("Status: year True").wait_for()
    assert page.evaluate(RED) == [255, 0, 0, 255]  # drawn in hydrated(), and kept through the re-render
    page.get_by_text("Note: empty").wait_for()
    page.get_by_role("button", name="Save").click()
    page.get_by_text("Note: saved").wait_for()
    page.reload()
    page.get_by_text("Note: kept").wait_for()  # from localStorage
    assert errors == []
    context.close()


def test_modules_load_from_the_app_and_from_a_cdn_the_csp_allows(browser, site):
    url, cdn_url = site
    page = browser.new_page()
    errors = collect_errors(page)
    response = page.goto(url)
    assert cdn_url in response.headers["content-security-policy"]
    page.get_by_text("Status: year True").wait_for()
    assert page.get_attribute("#lab-box", "aria-busy") == "true"
    page.get_by_role("button", name="Load").click()
    page.get_by_text("Status: drawn 5").wait_for()  # len("empty")
    assert page.evaluate("() => document.body.dataset.confetti") == '{"particleCount":3}'
    # Re-rendered since: what code added to the elements stays, what render() stopped setting goes.
    assert page.evaluate("() => document.querySelector('canvas').dataset.drawn") == "5"
    assert page.inner_html("#lab-box") == "<b>chart</b>" and page.inner_text("#inner-box") == "inner"
    assert page.get_attribute("#lab-box", "aria-busy") is None
    assert errors == []
    page.close()
