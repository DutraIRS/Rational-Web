"""VirtualList: only the rows in view are rendered, and scrolling brings in the others."""

import pytest

from rational import App, Page, Text, VirtualList
from rational.testing import TestClient

LINES = [f"line {i}" for i in range(10_000)]


def open_page(make):
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return make()

    return TestClient(app).open("/")


def log():
    return VirtualList(rows=LINES, render_row=Text, row_height=20, height=200, label="Log")


def rows(view):
    return [li.text for li in view.dom.find_all("li")]


def spacers(view):
    return [int(svg.get("height")) for svg in view.dom.find_all("svg")]


def scroll(view, top, label="Log"):
    region = view.find(label, "scroll")
    sizes = {"left": 0, "content_width": 300, "view_width": 300, "content_height": 200_000, "view_height": 200}
    return view.fire(region.get("data-rw-on-scroll"), {"data": {"top": top, **sizes}})


def test_only_the_rows_in_view_and_a_screenful_more_are_rendered():
    view = open_page(log)
    assert rows(view) == LINES[:20]  # ten in view, ten below; none above the first
    assert spacers(view) == [0, (10_000 - 20) * 20]  # the scrollbar has the whole list's length
    first = view.dom.find_all("li")[0]
    assert first.get("aria-posinset") == "1" and first.get("aria-setsize") == "10000"
    (region,) = view.dom.find_all("div", role="region")
    assert region.get("aria-label") == "Log" and region.get("tabindex") == "0"


def test_scrolling_renders_the_rows_now_in_view():
    view = open_page(log)
    scroll(view, 50_000)  # row 2500 at the top
    assert rows(view) == LINES[2490:2520]
    assert spacers(view) == [2490 * 20, (10_000 - 2520) * 20]
    assert view.dom.find_all("li")[0].get("aria-posinset") == "2491"


def test_a_position_past_either_end_shows_the_end():
    view = open_page(log)
    scroll(view, 90_000_000)  # what a forged event could say
    assert rows(view)[-1] == "line 9999" and spacers(view)[1] == 0
    scroll(view, -500)
    assert rows(view)[0] == "line 0" and spacers(view)[0] == 0


def test_rows_can_be_loaded_one_window_at_a_time():
    asked = []

    async def people(start, stop):
        asked.append((start, stop))
        return [f"person {i}" for i in range(start, stop)]

    view = open_page(
        lambda: VirtualList(count=1_000, load=people, render_row=Text, row_height=50, height=500, label="People")
    )
    assert asked == [(0, 20)] and rows(view)[0] == "person 0"
    scroll(view, 5_000, label="People")  # row 100
    assert asked[-1] == (90, 120) and rows(view)[0] == "person 90"


def test_a_load_that_returns_fewer_rows_keeps_the_lists_length():
    view = open_page(
        lambda: VirtualList(count=100, load=lambda start, stop: ["only"], render_row=Text, row_height=10, label="Few")
    )
    assert rows(view) == ["only"] and sum(spacers(view)) + 10 == 100 * 10


def test_overscan_sets_how_many_rows_are_kept_on_each_side():
    view = open_page(
        lambda: VirtualList(rows=LINES, render_row=Text, row_height=20, height=200, overscan=2, label="Log")
    )
    scroll(view, 2_000)  # row 100
    assert rows(view) == LINES[98:112]


@pytest.mark.parametrize(
    "props",
    [
        {},  # no rows at all
        {"rows": LINES, "count": 3, "load": lambda start, stop: []},  # rows and a loader
        {"count": 3},  # a count with nothing to load
        {"rows": LINES, "row_height": 0},
        {"rows": LINES, "height": 0},
        {"rows": LINES, "overscan": -1},
        {"rows": range(1_000_000)},  # 20 million pixels: more than a browser will scroll
    ],
)
def test_a_list_it_cannot_show_is_refused(props):
    with pytest.raises(ValueError):
        VirtualList(render_row=Text, label="Log", **{"row_height": 20, **props})
