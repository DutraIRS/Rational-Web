"""The pointer, hover, focus, key, scroll, touch and drag events: markup, typed payloads, hostile input."""

import json

import pytest

from rational import (
    App,
    Component,
    Drag,
    Event,
    KeyPress,
    Page,
    Pointer,
    Scroll,
    Touch,
    h,
    throttle,
)
from rational.binding import EventValidationError, bind_payload, check_signature
from rational.rendering import to_html
from rational.rendering.nodes import EVENT_NAMES, HIGH_FREQUENCY_EVENTS
from rational.testing import TestClient

POINTER = {"x": 10.5, "y": 20, "offset_x": 5, "offset_y": 6, "width": 100, "height": 40, "button": 0, "buttons": 1}
KEY = {"key": "a", "code": "KeyA", "repeat": False, "ctrl": True}
SCROLL = {"top": 120, "left": 0, "content_height": 5000, "content_width": 300, "view_height": 400, "view_width": 300}
TOUCH = {
    "touches": [{"id": 1, "x": 1, "y": 2}, {"id": 2, "x": 3, "y": 4}],
    "changed": [{"id": 2, "x": 3, "y": 4}],
    "width": 50,
    "height": 50,
}
DRAG = {**POINTER, "item": "task-7", "keyboard": False}


SEEN: list[tuple[str, object]] = []  # what the handlers were given, in order


class Playground(Component):
    def pointer(self, p: Pointer):
        SEEN.append(("pointer", p))

    def pressed(self, k: KeyPress):
        SEEN.append(("key", k))

    def scrolled(self, s: Scroll):
        SEEN.append(("scroll", s))

    def touched(self, t: Touch):
        SEEN.append(("touch", t))

    def drag(self, d: Drag):
        SEEN.append(("drag", d))

    def hover(self, over: bool):
        SEEN.append(("hover", over))

    def focused(self, value: str):
        SEEN.append(("focus", value))

    def raw(self, event: Event):
        SEEN.append(("raw", event))

    def render(self):
        return h(
            "div",
            h("div", "move", on_pointermove=self.pointer, on_pointerdown=self.pointer, on_pointerup=self.pointer),
            h("div", "enterleave", on_pointerenter=self.pointer, on_pointerleave=self.pointer),
            h("div", "hoverbox", on_hover=self.hover),
            h("input", aria_label="focusbox", on_focus=self.focused, on_blur=self.focused, on_keyup=self.pressed),
            h("div", "keydownbox", on_keydown=self.pressed, on_enter=self.pressed),
            h("div", "scrollbox", on_scroll=self.scrolled),
            h("div", "touchbox", on_touchstart=self.touched, on_touchmove=self.touched, on_touchend=self.touched),
            h("div", "dragbox", drag="task-7", on_dragstart=self.drag, on_dragend=self.drag),
            h("div", "dropbox", on_dragover=self.drag, on_drop=self.drag),
            h("div", "rawbox", on_pointerdown=self.raw),
            h("button", "clickbox", on_click=self.pointer),
        )


@pytest.fixture(autouse=True)
def clear_seen():
    SEEN.clear()


@pytest.fixture
def app():
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Playground()

    return app


@pytest.fixture
def page(app):
    return TestClient(app).open("/")


def fire(page, text, event, payload, *, check=True):
    return page.fire(page.find(text, event).attrs[f"data-rw-on-{event}"], payload, check=check)


def log(_page=None):
    return list(SEEN)


# -- markup -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(EVENT_NAMES))
def test_every_event_name_becomes_a_handler_attribute(name):
    node = h("div", **{f"on_{name}": lambda: None})
    assert [event for event, _ in node.events] == [name]


def test_the_new_events_are_declared_like_the_old_ones(page):
    html = page.html
    for event in (
        "pointermove",
        "pointerdown",
        "pointerup",
        "pointerenter",
        "pointerleave",
        "hover",
        "focus",
        "blur",
        "keyup",
        "scroll",
        "touchstart",
        "touchmove",
        "touchend",
        "dragstart",
        "dragend",
        "dragover",
        "drop",
    ):
        assert f"data-rw-on-{event}=" in html, event


def test_an_event_that_does_not_exist_is_refused_where_it_is_declared():
    with pytest.raises(ValueError, match="unsupported event 'mousemove'"):
        h("div", on_mousemove=lambda: None)
    with pytest.raises(ValueError, match="unsupported event 'wheel'"):
        h("div", on_wheel=lambda: None)


def test_drag_makes_an_element_draggable_and_focusable():
    html = to_html(h("li", "one", drag="task-1"))
    assert 'data-rw-drag="task-1"' in html and 'draggable="true"' in html and 'tabindex="0"' in html


def test_drag_keeps_the_tabindex_it_was_given_and_accepts_a_number():
    html = to_html(h("li", "one", drag=3, tabindex=-1))
    assert 'data-rw-drag="3"' in html and 'tabindex="-1"' in html and 'tabindex="0"' not in html


@pytest.mark.parametrize("item", [None, False])
def test_drag_none_means_this_one_stays_put(item):
    html = to_html(h("li", "one", drag=item))
    assert "draggable" not in html and "data-rw-drag" not in html


def test_the_browser_is_told_how_often_to_send_a_throttled_handler():
    class Moves(Component):
        @throttle(0.25)
        def moved(self, p: Pointer): ...

        def render(self):
            return h("div", on_pointermove=self.moved, on_scroll=lambda: None)

    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Moves()

    html = TestClient(app).open("/").html
    assert 'data-rw-throttle-pointermove="250"' in html
    assert "data-rw-throttle-scroll" not in html  # a handler without @throttle gets the browser's default


def test_throttle_belongs_on_events_that_arrive_in_streams():
    class Clicks(Component):
        @throttle(0.5)
        def clicked(self): ...

        def render(self):
            return h("button", "x", on_click=self.clicked)

    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Clicks()

    with pytest.raises(TypeError, match="@throttle on the on_click handler"):
        TestClient(app).open("/")
    assert {"pointermove", "scroll", "touchmove", "dragover"} == HIGH_FREQUENCY_EVENTS


@pytest.mark.parametrize("seconds", [0, -1, 61, float("nan")])
def test_throttle_refuses_a_nonsense_wait(seconds):
    with pytest.raises(ValueError, match="throttle needs"):
        throttle(seconds)


def test_a_handler_must_ask_for_the_payload_of_its_own_event():
    def wrong(s: Scroll): ...

    check_signature(wrong, "scroll")
    with pytest.raises(TypeError, match=r"on_click handler .* asks for a Scroll, but that event sends a Pointer"):
        check_signature(wrong, "click")
    with pytest.raises(TypeError, match="but that event sends no typed payload"):
        check_signature(wrong, "input")


# -- typed payloads -------------------------------------------------------------------------------------


def test_pointer_events_reach_the_handler_as_a_pointer(page):
    for text, event in (("move", "pointermove"), ("move", "pointerdown"), ("enterleave", "pointerenter")):
        fire(page, text, event, {"data": POINTER})
    seen = [p for kind, p in log(page) if kind == "pointer"]
    assert len(seen) == 3
    assert seen[0] == Pointer(x=10.5, y=20, offset_x=5, offset_y=6, width=100, height=40, buttons=1)
    assert seen[0].pointer_type == "mouse" and seen[0].ctrl is False


def test_a_click_can_ask_where_it_happened(page):
    fire(page, "clickbox", "click", {"data": {**POINTER, "shift": True}})
    ((_, pointer),) = log(page)
    assert pointer.x == 10.5 and pointer.shift is True


def test_an_old_style_click_without_data_still_works(page):
    fire(page, "clickbox", "click", {}, check=False)
    assert page.last["error"]["code"] == "validation_error"  # it asked for a Pointer, so it needs one


def test_key_events_carry_the_key_and_modifiers(page):
    fire(page, "focusbox", "keyup", {"key": "a", "value": "abc", "data": KEY})
    fire(page, "keydownbox", "keydown", {"key": "a", "value": None, "data": KEY})
    fire(page, "keydownbox", "enter", {"key": "Enter", "value": None, "data": {**KEY, "key": "Enter", "ctrl": False}})
    keys = [k for kind, k in log(page) if kind == "key"]
    assert [k.key for k in keys] == ["a", "a", "Enter"]
    assert keys[0].ctrl and keys[0].code == "KeyA" and not keys[0].repeat


def test_scroll_carries_the_position_and_the_sizes(page):
    fire(page, "scrollbox", "scroll", {"data": SCROLL})
    ((_, scroll),) = log(page)
    assert (scroll.top, scroll.content_height, scroll.view_height) == (120, 5000, 400)


def test_touch_carries_every_finger(page):
    fire(page, "touchbox", "touchstart", {"data": TOUCH})
    ((_, touch),) = log(page)
    assert [t.id for t in touch.touches] == [1, 2] and [t.id for t in touch.changed] == [2]
    assert touch.changed[0].x == 3


def test_drag_events_say_what_was_dragged(page):
    fire(page, "dragbox", "dragstart", {"data": DRAG})
    fire(page, "dropbox", "drop", {"data": {**DRAG, "keyboard": True}})
    fire(page, "dragbox", "dragend", {"data": {**DRAG, "dropped": True}})
    drags = [d for kind, d in log(page) if kind == "drag"]
    assert [d.item for d in drags] == ["task-7"] * 3
    assert [d.keyboard for d in drags] == [False, True, False]
    assert [d.dropped for d in drags] == [None, None, True]


def test_something_dragged_in_from_outside_has_no_item(page):
    fire(page, "dropbox", "drop", {"data": {**POINTER, "item": None}})
    ((_, drag),) = log(page)
    assert drag.item is None


def test_hover_hands_over_a_bool_and_focus_the_value(page):
    fire(page, "hoverbox", "hover", {"value": True})
    fire(page, "hoverbox", "hover", {"value": False})
    fire(page, "focusbox", "focus", {"value": "hello"})
    assert log(page) == [("hover", True), ("hover", False), ("focus", "hello")]


def test_the_generic_event_carries_the_data_too(page):
    fire(page, "rawbox", "pointerdown", {"value": 3, "data": POINTER})
    ((_, event),) = log(page)
    assert event.name == "pointerdown" and event.data["x"] == 10.5 and event.value == 3


def test_the_generic_event_gets_no_data_it_was_not_sent():
    event = bind_payload(lambda e: None, "x", {})  # no annotation: the raw value, which is nothing
    assert event == [None]

    def takes_event(e: Event): ...

    (got,) = bind_payload(takes_event, "pointermove", {"data": "not a dict"})
    assert got.data == {}


# -- hostile input --------------------------------------------------------------------------------------

HOSTILE = [
    pytest.param("pointermove", "move", {"data": {**POINTER, "x": 1e30}}, id="huge-x"),
    pytest.param("pointermove", "move", {"data": {**POINTER, "y": -1e9}}, id="huge-negative-y"),
    pytest.param("pointermove", "move", {"data": {**POINTER, "x": "10"}}, id="number-as-string"),
    pytest.param("pointermove", "move", {"data": {**POINTER, "x": True}}, id="bool-as-number"),
    pytest.param("pointermove", "move", {"data": {**POINTER, "x": None}}, id="null-coordinate"),
    pytest.param("pointermove", "move", {"data": {**POINTER, "x": [1]}}, id="list-as-number"),
    pytest.param("pointermove", "move", {"data": {**POINTER, "width": -1}}, id="negative-size"),
    pytest.param("pointermove", "move", {"data": {**POINTER, "buttons": 1_000_000}}, id="buttons-out-of-range"),
    pytest.param("pointermove", "move", {"data": {**POINTER, "button": 1.5}}, id="fractional-button"),
    pytest.param("pointermove", "move", {"data": {**POINTER, "pointer_type": "laser"}}, id="unknown-pointer"),
    pytest.param("pointermove", "move", {"data": {**POINTER, "ctrl": "yes"}}, id="modifier-as-string"),
    pytest.param("pointermove", "move", {"data": {"y": 1}}, id="missing-x"),
    pytest.param("pointermove", "move", {"data": 5}, id="data-is-a-number"),
    pytest.param("pointermove", "move", {"data": [POINTER]}, id="data-is-a-list"),
    pytest.param("pointermove", "move", {"data": "x" * 10_000}, id="data-is-a-string"),
    pytest.param("pointermove", "move", {}, id="no-data"),
    pytest.param("pointermove", "move", {"data": SCROLL}, id="scroll-data-for-a-pointer"),
    pytest.param("keyup", "focusbox", {"data": {**KEY, "key": "k" * 65}}, id="long-key"),
    pytest.param("keyup", "focusbox", {"data": {**KEY, "key": 7}}, id="key-is-a-number"),
    pytest.param("keyup", "focusbox", {"data": {**KEY, "repeat": 1}}, id="repeat-is-a-number"),
    pytest.param("scroll", "scrollbox", {"data": {**SCROLL, "top": 1e300}}, id="scroll-huge"),
    pytest.param("scroll", "scrollbox", {"data": {**SCROLL, "view_height": -5}}, id="scroll-negative-size"),
    pytest.param("scroll", "scrollbox", {"data": {k: v for k, v in SCROLL.items() if k != "top"}}, id="scroll-missing"),
    pytest.param("touchstart", "touchbox", {"data": {"touches": [{"id": 1, "x": 1, "y": 1}] * 21}}, id="21-fingers"),
    pytest.param("touchstart", "touchbox", {"data": {"touches": [{"id": -1, "x": 1, "y": 1}]}}, id="negative-id"),
    pytest.param("touchstart", "touchbox", {"data": {"touches": [{"id": 1, "x": 1}]}}, id="finger-without-y"),
    pytest.param("touchstart", "touchbox", {"data": {"touches": "none"}}, id="touches-is-a-string"),
    pytest.param("touchstart", "touchbox", {"data": {"touches": [1, 2]}}, id="touches-are-numbers"),
    pytest.param("drop", "dropbox", {"data": {**DRAG, "item": "i" * 257}}, id="long-item"),
    pytest.param("drop", "dropbox", {"data": {**DRAG, "item": 7}}, id="item-is-a-number"),
    pytest.param("drop", "dropbox", {"data": {**DRAG, "item": {"id": 7}}}, id="item-is-an-object"),
    pytest.param("drop", "dropbox", {"data": {**DRAG, "dropped": "maybe"}}, id="dropped-is-a-string"),
    pytest.param("hover", "hoverbox", {"value": "sideways"}, id="hover-is-not-a-bool"),
    pytest.param("hover", "hoverbox", {"value": {"over": True}}, id="hover-is-an-object"),
]


@pytest.mark.parametrize(("event", "text", "payload"), HOSTILE)
def test_a_payload_that_breaks_a_bound_never_reaches_the_handler(page, event, text, payload):
    data = fire(page, text, event, payload, check=False)
    assert data["error"]["code"] == "validation_error"
    assert log(page) == []


def test_extra_fields_are_dropped_not_passed_on(page):
    fire(page, "move", "pointermove", {"data": {**POINTER, "__class__": "x", "is_admin": True}, "evil": 1})
    ((_, pointer),) = log(page)
    assert not hasattr(pointer, "is_admin") and "is_admin" not in pointer.model_dump()


def test_a_non_finite_number_in_the_request_body_is_refused(page):
    """JSON from a browser has no NaN, but Python's parser accepts it, so a hand-made request could send one."""
    body = json.dumps(
        {
            "v": 1,
            "page": page.manifest["page"],
            "rev": page.manifest["rev"],
            "handler": page.find("move", "pointermove").attrs["data-rw-on-pointermove"],
            "payload": {"data": {**POINTER, "x": "NaN"}},
        }
    ).replace('"NaN"', "NaN")
    response = page.client.http.post(
        page.manifest["endpoint"],
        content=body,
        headers={"X-RW-CSRF": page.manifest["csrf"], "Content-Type": "application/json"},
    )
    assert response.json()["error"]["code"] == "validation_error"
    assert log(page) == []


def test_a_handler_the_page_never_declared_is_refused(page):
    data = page.fire("c1.999", {"data": POINTER}, check=False)
    assert data["error"]["code"] == "stale"
    assert log(page) == []


def test_a_handler_runs_with_the_payload_of_the_event_it_was_declared_for(page):
    """The page registers a handler for one event; the payload is read as that event's, whatever else it carries."""
    fire(page, "scrollbox", "scroll", {"data": SCROLL, "form": {"x": 1}, "value": "ignored"})
    ((_, scroll),) = log(page)
    assert scroll.top == 120


def test_bounds_hold_at_their_edges():
    ok = bind_payload(lambda p: None, "x", {})  # nothing to bind: the raw value
    assert ok == [None]

    def pointer(p: Pointer): ...

    (edge,) = bind_payload(pointer, "pointermove", {"data": {"x": 100_000_000, "y": -100_000_000}})
    assert edge.x == 100_000_000 and edge.y == -100_000_000
    with pytest.raises(EventValidationError):
        bind_payload(pointer, "pointermove", {"data": {"x": 100_000_001, "y": 0}})


def test_handlers_made_by_one_factory_validate_their_own_payload_types():
    from pydantic import BaseModel

    class Point(BaseModel):
        x: int

    class Label(BaseModel):
        text: str

    def handler_for(model):
        def handle(data):
            return data

        handle.__annotations__["data"] = model  # one code object, a payload type each
        return handle

    (point,) = bind_payload(handler_for(Point), "submit", {"form": {"x": "3"}})
    (label,) = bind_payload(handler_for(Label), "submit", {"form": {"text": "hi"}})
    assert point == Point(x=3) and label == Label(text="hi")
