"""What a page view keeps in memory between requests (review 2026-12-05, leak 3)."""

import gc
import types
from collections import deque

from rational import App, Button, Column, Input, Limits, Page, State, Style, Text
from rational.testing import TestClient

MARKER = "kept-in-memory-7f3a"


def text_kept_alive(root, *, shared, limit=200_000):
    """The ``str`` and ``bytes`` objects that ``root`` keeps alive, nearest first.

    Classes, modules and ``shared`` (what every page view refers to) are not looked into, and of a
    function only what it closes over.
    """
    seen = {id(obj) for obj in shared}
    queue = deque([root])
    found = []
    while queue and len(seen) < limit:
        obj = queue.popleft()
        if id(obj) in seen or isinstance(obj, (type, types.ModuleType)):
            continue
        seen.add(id(obj))
        if isinstance(obj, (str, bytes, bytearray)):
            found.append(obj)
        elif isinstance(obj, types.FunctionType):
            queue.extend(cell.cell_contents for cell in obj.__closure__ or () if _filled(cell))
        else:
            queue.extend(gc.get_referents(obj))
    return found


def _filled(cell):
    try:
        cell.cell_contents  # noqa: B018 - raises for a cell that holds nothing yet
    except ValueError:
        return False
    return True


def test_a_page_view_does_not_keep_the_body_of_its_last_event():
    """It kept the whole request, so up to 64 KiB for every open page view, until the next event."""
    app = App()

    @app.page("/")
    class Home(Page):
        length = State(0)

        def typed(self, value: str):
            self.length = len(value)

        def render(self):
            return Column(Input("note", on_input=self.typed), Text(f"{self.length} characters"))

    view = TestClient(app).open("/")
    view.input("note", MARKER * 2000)
    assert "38000 characters" in view.text

    runtime = app.pages.get(view.manifest["page"])
    kept = text_kept_alive(runtime, shared=[app])
    assert not [text for text in kept if MARKER in str(text)]
    assert runtime.context.request.headers["content-type"] == "application/json"  # what describes it stays


def test_styles_built_from_changing_values_do_not_pile_up(monkeypatch):
    """5,000 clicks left 5,002 classes, here and in the browser: one for each value the style ever had."""
    monkeypatch.setattr("rational.runtime.MAX_PAGE_STYLES", 20)
    app = App(limits=Limits(event_burst=1000))

    @app.page("/")
    class Home(Page):
        width = State(0)

        def grow(self):
            self.width += 1

        def render(self):
            return Column(
                Text("bar", style=Style(width=f"{self.width}px")),
                Button("Grow", on_click=self.grow, style=Style(padding="3px")),
            )

    view = TestClient(app).open("/")
    runtime = app.pages.get(view.manifest["page"])
    in_use = len(runtime.sheet)
    restarts = []
    for click in range(1, 101):
        data = view.click("Grow")
        if data.get("css_reset"):
            restarts.append(click)
            # The browser drops every rule it holds: it gets the whole page, and each rule the page uses now.
            assert [patch["op"] for patch in data["patches"]] == ["morph"]
            assert any(f"width:{click}px" in rule for rule in data["css"])
            assert any("padding:3px" in rule for rule in data["css"])
            assert len(runtime.sheet) == in_use
        assert len(runtime.sheet) <= 21
    assert len(restarts) >= 4


def test_a_page_that_uses_many_styles_does_not_restart_its_style_sheet_on_every_event(monkeypatch):
    monkeypatch.setattr("rational.runtime.MAX_PAGE_STYLES", 20)
    app = App()

    @app.page("/")
    class Home(Page):
        clicks = State(0)

        def click(self):
            self.clicks += 1

        def render(self):
            cells = [Text(str(n), style=Style(width=f"{n}px")) for n in range(60)]  # more than the limit, all in use
            return Column(*cells, Button(f"Clicked {self.clicks}", on_click=self.click))

    view = TestClient(app).open("/")
    restarts = [bool(view.click(f"Clicked {n}").get("css_reset")) for n in range(10)]
    assert restarts.count(True) <= 1
