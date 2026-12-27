"""The previews in the docs (``docs/_ext/live.py``), in a small site of their own."""

import functools
import http.server
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from tests.browser._support import collect_errors, playwright

pytest.importorskip("furo")
expect = playwright.expect

pytestmark = pytest.mark.browser

DOCS = Path(__file__).resolve().parent.parent.parent / "docs"

CONF = f"""
import sys
sys.path.insert(0, {str(DOCS / "_ext")!r})
extensions = ["live"]
html_theme = "furo"
html_static_path = [{str(DOCS / "_static")!r}]
html_favicon = {str(DOCS / "_static" / "logo.svg")!r}
"""

INDEX = """
Previews
========

.. live-index::

Buttons
-------

.. live::

   def save():
       raise RuntimeError("there is no server to run this")

   Column(
       Button("Save", on_click=save),
       Link("Away", href="https://example.com/"),
       Disclosure("More", Skeleton(height="200px")),
   )

Menus
-----

.. live::
   :click: #menu-button

   Menu("Actions", MenuItem("Rename"), id="menu")

Files
-----

.. live::

   def save(file: UploadedFile):
       pass

   FileInput("Photo", on_upload=save)

Fixed
-----

.. live::
   :theme: eink
   :mode: dark

   Text("Black")

An app
------

.. live:: app.py
"""

APP = """
from rational import App, Heading, Page

app = App(theme="retro")


@app.page("/")
class Home(Page):
    def render(self):
        return Heading("Its own theme", level=1)


if __name__ == "__main__":
    app.run()
"""


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


def build(source, out):
    return subprocess.run(
        [sys.executable, "-m", "sphinx", "-W", "-q", "-b", "html", str(source), str(out)],
        check=False,
        capture_output=True,
        text=True,
        timeout=50,
    )


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    source, out = tmp_path_factory.mktemp("source"), tmp_path_factory.mktemp("site")
    for name, text in {"conf.py": CONF, "index.rst": INDEX, "app.py": APP}.items():
        (source / name).write_text(text, "utf-8")
    result = build(source, out)
    assert result.returncode == 0, result.stdout + result.stderr
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=out))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/index.html"
    server.shutdown()


@pytest.fixture
def page(browser, site):
    context = browser.new_context(color_scheme="light", viewport={"width": 1200, "height": 3000})
    page = context.new_page()
    errors = collect_errors(page)
    page.goto(site)
    yield page
    assert errors == []
    context.close()


def preview(page, section):
    return page.frame_locator(f"#{section} .live iframe")


def background(page, section):
    return preview(page, section).locator("body").evaluate("(body) => getComputedStyle(body).backgroundColor")


def test_a_theme_is_chosen_for_all_previews_and_kept(page):
    button = preview(page, "buttons").get_by_role("button", name="Save")
    expect(button).to_have_css("background-color", "rgb(79, 70, 229)")  # modern
    page.locator("#menus").get_by_label("Theme").select_option("soft")
    expect(button).to_have_css("background-color", "rgb(15, 118, 110)")
    expect(page.locator("#buttons").get_by_label("Theme")).to_have_value("soft")
    page.reload()
    expect(button).to_have_css("background-color", "rgb(15, 118, 110)")
    expect(page.locator("#buttons").get_by_label("Theme")).to_have_value("soft")


def test_light_and_dark_follow_the_docs_unless_fixed(page):
    body = preview(page, "buttons").locator("body")
    expect(body).to_have_css("background-color", "rgb(248, 250, 252)")
    page.evaluate("localStorage.setItem('theme', 'dark')")  # as Furo's button does
    expect(body).to_have_css("background-color", "rgb(11, 16, 32)")
    assert background(page, "fixed") == "rgb(0, 0, 0)"
    assert page.locator("#fixed figcaption").text_content() == "Theme: eink, dark"
    assert page.locator("#fixed select").count() == 0


def test_an_app_keeps_its_own_theme(page):
    page.locator("#menus").get_by_label("Theme").select_option("soft")
    expect(preview(page, "an-app").get_by_role("heading")).to_be_visible()
    assert background(page, "an-app") == "rgb(238, 240, 242)"  # retro


def test_a_frame_is_as_tall_as_its_page(page):
    frame = page.locator("#buttons .live iframe")
    fits = "(frame) => frame.offsetHeight === frame.contentDocument.documentElement.offsetHeight"
    page.wait_for_function(fits, arg=frame.element_handle())
    before = frame.bounding_box()["height"]
    preview(page, "buttons").locator("summary").click()
    page.wait_for_function(
        f"(frame) => ({fits})(frame) && frame.offsetHeight > {before + 150}", arg=frame.element_handle()
    )


def test_nothing_leaves_the_page(page):
    sent = []
    frame = preview(page, "buttons")
    expect(frame.get_by_role("button", name="Save")).to_be_visible()
    page.wait_for_load_state("networkidle")
    page.on("request", lambda request: sent.append(request.url))
    frame.get_by_role("button", name="Save").click()
    frame.get_by_role("link", name="Away").click()
    preview(page, "files").get_by_label("Photo").set_input_files(
        {"name": "me.png", "mimeType": "image/png", "buffer": b"\x89PNG"}
    )
    page.wait_for_timeout(300)
    assert sent == []


def test_the_index_shows_what_is_open_and_leaves_the_focus_alone(page):
    pictures = page.locator(".live-index li")
    assert pictures.locator("a").all_text_contents() == ["Buttons", "Menus", "Files", "Fixed", "An app"]
    expect(pictures.nth(1).frame_locator("iframe").locator("[role=menuitem]")).to_be_visible()
    expect(preview(page, "menus").locator("[role=menuitem]")).to_be_hidden()
    assert page.evaluate("document.activeElement === document.body")
    pictures.nth(1).click()
    assert page.url.endswith("#menus")


def test_an_example_that_fails_stops_the_build(tmp_path):
    (tmp_path / "conf.py").write_text(CONF, "utf-8")
    (tmp_path / "index.rst").write_text("Title\n=====\n\n.. live::\n\n   Button('Save', variant='pink')\n", "utf-8")
    result = build(tmp_path, tmp_path / "out")
    assert result.returncode != 0
    assert "index.rst:4" in result.stderr and "unknown button variant 'pink'" in result.stderr
