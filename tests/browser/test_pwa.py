"""Pwa in a real browser: the worker installs, and offline a page opens as the offline page."""

import pytest

from rational import App, Page, Text
from rational.pwa import Icon, Pwa
from tests.browser._support import collect_errors, serve

pytestmark = pytest.mark.browser

# A 1x1 PNG is enough for the manifest to name an icon that exists.
PIXEL = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201e221bc330000000049454e44ae426082"
)


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    folder = tmp_path_factory.mktemp("static")
    (folder / "icon.png").write_bytes(PIXEL)
    app = App(title="Notes", csp=True)
    app.static("/static", str(folder))
    Pwa(app, icons=[Icon("/static/icon.png", "1x1")], precache=["/static/icon.png"])

    @app.page("/")
    class Home(Page):
        def render(self):
            return Text("Home page")

    @app.page("/other")
    class Other(Page):
        def render(self):
            return Text("Other page")

    server, thread, url = serve(app)
    yield url
    server.should_exit = True
    thread.join(timeout=5)


def test_offline_a_page_opens_as_the_offline_page_and_online_again_as_itself(browser, url):
    if browser.browser_type.name != "chromium":
        pytest.skip("Playwright's offline mode reaches service workers in Chromium only")
    context = browser.new_context(locale="en-US")
    page = context.new_page()
    errors = collect_errors(page)
    page.goto(url)
    page.wait_for_function("() => navigator.serviceWorker.controller !== null")  # installed, and claimed this page
    context.set_offline(True)
    page.goto(url + "/other")
    assert page.locator("h1").text_content() == "You are offline"
    assert page.title() == "You are offline · Notes"
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") != "rgba(0, 0, 0, 0)"  # its stylesheet
    context.set_offline(False)
    page.get_by_text("Try again").click()
    page.wait_for_selector("text=Other page")
    assert [e for e in errors if "ERR_INTERNET_DISCONNECTED" not in e] == []  # the worker's fetch, offline
    context.close()


def test_the_worker_keeps_only_the_offline_page_its_stylesheet_and_the_listed_files(browser, url):
    context = browser.new_context()
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("() => navigator.serviceWorker.controller !== null")
    cached = page.evaluate(
        "caches.keys().then(names => Promise.all(names.map(n => caches.open(n).then(c => c.keys()))))"
        ".then(lists => lists.flat().map(r => new URL(r.url).pathname))"
    )
    assert sorted(cached) == ["/_rational/offline.html", "/_rational/theme.css", "/static/icon.png"]
    context.close()
