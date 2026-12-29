"""A page kept from before a deploy asks for component scripts that the deploy deleted (#79)."""

import asyncio
import threading

import pytest
from starlette.responses import FileResponse, HTMLResponse, Response

from rational import App, Button, Link, Page, State, Text, h
from rational.client import ClientComponent
from rational.export import export_site
from tests.browser._support import playwright, serve

expect = playwright.expect
pytestmark = pytest.mark.browser


def make_app(release):
    """The site at one release: only ``Inner`` changes, so ``Outer`` keeps its script."""
    if release == "old":

        class Inner(ClientComponent):
            def render(self):
                return Text("old inner", id="inner")

    else:

        class Inner(ClientComponent):
            def render(self):
                return Text("new inner", id="inner")

    class Outer(ClientComponent):
        clicks = State(0)

        def click(self):
            self.clicks += 1

        def render(self):
            return h("div", Button(f"Clicks: {self.clicks}", on_click=self.click), Inner())

    class Plain(ClientComponent):
        def render(self):
            return Text("plain", id="plain")

    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Outer()

    @app.page("/start")
    class Start(Page):
        def render(self):
            return h("main", Plain(), Link("Home", href="/"))

    return app


class Site:
    """A static host whose deploys replace the folder. It counts the pages it sends."""

    def __init__(self, old, new):
        self.old, self.new = old, new
        self.folder = old
        self.stale = False  # a CDN that still sends the old pages
        self.down = False  # scripts answer 503
        self.pages = []

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            await self.answer(scope["path"])(scope, receive, send)

    def answer(self, path):
        if not path.startswith("/_rational/"):
            self.pages.append(path)
            page = (self.old if self.stale else self.folder) / path.strip("/") / "index.html"
            return HTMLResponse(page.read_text("utf-8"), headers={"cache-control": "max-age=3600"})
        file = self.folder / path.strip("/")
        if self.down and "/c/" in path:
            return Response(status_code=503)
        # the scripts are not kept: a browser that has them needs nothing from the host
        return FileResponse(file, headers={"cache-control": "no-store"}) if file.exists() else Response(status_code=404)


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    folders = [tmp_path_factory.mktemp(release) for release in ("old", "new")]

    async def export():
        for folder in folders:
            await export_site(make_app("old" if folder is folders[0] else "new"), folder)

    worker = threading.Thread(target=lambda: asyncio.run(export()))  # Playwright's event loop runs in this thread
    worker.start()
    worker.join()
    scripts = [{file.name for file in (folder / "_rational" / "c").iterdir()} for folder in folders]
    assert len(scripts[0] & scripts[1]) == 2 and len(scripts[0] ^ scripts[1]) == 2  # only Inner's has a new name
    return folders


@pytest.fixture
def site(exported):
    site = Site(*exported)
    server, thread, site.url = serve(site)
    yield site
    server.should_exit = True
    thread.join()


@pytest.fixture
def context(browser):
    context = browser.new_context()
    context.add_init_script("window.heard = []; addEventListener('rw:error', (e) => heard.push(e.detail));")
    yield context
    context.close()


def logged(page):
    """What Rational writes to the console as errors."""
    lines = []
    page.on("console", lambda m: lines.append(m.text) if m.type == "error" and "[rational]" in m.text else None)
    return lines


def test_a_page_that_the_browser_kept_is_loaded_again(context, site):
    context.new_page().goto(site.url)
    site.folder = site.new
    page = context.new_page()
    lines = logged(page)
    page.goto(site.url)
    expect(page.locator("#inner")).to_have_text("new inner")
    page.get_by_role("button", name="Clicks: 0").click()
    expect(page.get_by_role("button", name="Clicks: 1")).to_be_visible()
    assert site.pages == ["/", "/"]  # the second visit got the page from the browser's cache, then a reload
    assert not lines and page.evaluate("heard") == []


def test_a_page_that_stays_old_is_loaded_once_more_and_says_what_is_missing(context, site):
    site.folder, site.stale = site.new, True
    page = context.new_page()
    lines = logged(page)
    page.goto(site.url)
    page.wait_for_function("window.heard.length")
    page.wait_for_timeout(500)
    assert site.pages == ["/", "/"]
    (error,) = page.evaluate("heard")
    assert error["code"] == "script_missing"
    assert ".Inner. " in error["message"] and ".Outer" not in error["message"]
    assert "/_rational/c/" in error["message"] and "(404)" in error["message"]
    assert lines == [f"[rational] {error['message']}"]
    page.get_by_role("button", name="Clicks: 0").click()  # what has its script still works
    expect(page.get_by_role("button", name="Clicks: 1")).to_be_visible()


def test_a_page_reached_by_a_link_is_loaded_again(context, site):
    site.folder, site.stale = site.new, True
    page = context.new_page()
    page.goto(f"{site.url}/start")
    expect(page.locator("#plain")).to_be_visible()
    with page.expect_response(lambda response: response.status == 404):
        page.get_by_role("link", name="Home").click()
        site.stale = False
    expect(page.locator("#inner")).to_have_text("new inner")
    page.get_by_role("button", name="Clicks: 0").click()
    expect(page.get_by_role("button", name="Clicks: 1")).to_be_visible()
    assert page.url == f"{site.url}/"


@pytest.mark.parametrize("reason", ["the host is down", "storage is off"])
def test_a_page_stays_when_a_reload_could_lose_it_or_repeat(context, site, reason):
    if reason == "storage is off":
        site.folder, site.stale = site.new, True
        context.add_init_script("Object.defineProperty(window, 'sessionStorage', {get() { throw new Error('off'); }})")
    else:
        site.down = True
    page = context.new_page()
    lines = logged(page)
    page.goto(site.url)
    page.wait_for_function("window.heard.length")
    page.wait_for_timeout(500)
    assert site.pages == ["/"]
    assert ("(503)" if site.down else "(404)") in lines[0]
    if site.down:
        assert "Outer" in lines[0]
