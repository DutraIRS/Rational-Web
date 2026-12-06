"""Typed payloads of the pointer, key, scroll, touch and drag events.

A handler asks for one by annotation: ``def moved(self, pointer: Pointer)``. The browser sends the numbers
in the event's ``data``; they are untrusted input, so every field has a type and a bound, and a payload
that breaks one never reaches the handler. Extra fields are dropped.

Coordinates are CSS pixels. ``x`` and ``y`` are relative to the browser window; ``offset_x`` and
``offset_y`` are relative to the element that has the handler, whose size is ``width`` by ``height``.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_PIXELS = 100_000_000  # a page taller than this is not a page; also keeps floats well inside what JSON carries
MAX_TOUCHES = 20  # a hand has ten fingers; a table may have more
MAX_ITEM_LENGTH = 256

Pixels = Annotated[float, Field(strict=True, ge=-MAX_PIXELS, le=MAX_PIXELS, allow_inf_nan=False)]
Size = Annotated[float, Field(strict=True, ge=0, le=MAX_PIXELS, allow_inf_nan=False)]
Key = Annotated[str, Field(strict=True, max_length=64)]


class EventData(BaseModel):
    """What the browser reports about an event. Immutable; subclass it to add methods, never fields."""

    model_config = ConfigDict(frozen=True, extra="ignore", strict=True, allow_inf_nan=False)


class Modifiers(EventData):
    """Which modifier keys were held down."""

    ctrl: bool = False
    alt: bool = False
    shift: bool = False
    meta: bool = False


class Pointer(Modifiers):
    """A mouse, pen or touch pointer: for ``on_click`` and the ``on_pointer*`` events.

    ``button`` is the button that changed (0 main, 1 middle, 2 secondary, -1 none, as for a move);
    ``buttons`` is a bit mask of the buttons held (1 main, 2 secondary, 4 middle).
    """

    x: Pixels
    y: Pixels
    offset_x: Pixels = 0
    offset_y: Pixels = 0
    width: Size = 0
    height: Size = 0
    button: Annotated[int, Field(strict=True, ge=-1, le=31)] = 0
    buttons: Annotated[int, Field(strict=True, ge=0, le=31)] = 0
    pointer_type: Literal["mouse", "pen", "touch"] = "mouse"
    pointer_id: Annotated[int, Field(strict=True, ge=0, le=2**31)] = 0


class KeyPress(Modifiers):
    """A key: for ``on_keydown``, ``on_keyup`` and ``on_enter``.

    ``key`` is what the key means (``"a"``, ``"Enter"``, ``"ArrowDown"``); ``code`` is where it sits on the
    keyboard (``"KeyA"``), whatever the layout.
    """

    key: Key
    code: Key = ""
    repeat: bool = False


class Scroll(EventData):
    """The scroll position of an element: for ``on_scroll``.

    ``top`` and ``left`` are how far it is scrolled; ``content_height`` and ``content_width`` the size of
    everything in it; ``view_height`` and ``view_width`` the size of what it shows.
    """

    top: Pixels
    left: Pixels
    content_height: Size
    content_width: Size
    view_height: Size
    view_width: Size


class TouchPoint(EventData):
    """One finger. ``id`` stays the same while it is on the screen."""

    id: Annotated[int, Field(strict=True, ge=0, le=2**53)]
    x: Pixels
    y: Pixels
    offset_x: Pixels = 0
    offset_y: Pixels = 0


class Touch(Modifiers):
    """Fingers on the screen: for ``on_touchstart``, ``on_touchmove``, ``on_touchend`` and ``on_touchcancel``.

    ``touches`` are all the fingers still touching the screen; ``changed`` are the ones that started,
    moved or lifted in this event.
    """

    touches: list[TouchPoint] = Field(default_factory=list, max_length=MAX_TOUCHES)
    changed: list[TouchPoint] = Field(default_factory=list, max_length=MAX_TOUCHES)
    width: Size = 0
    height: Size = 0


class Drag(Pointer):
    """A drag: for ``on_dragstart``, ``on_dragover``, ``on_drop`` and ``on_dragend``.

    ``item`` is what is being dragged: the ``drag=`` of the element picked up, as the browser reports it.
    It is untrusted input like any other, so check it before acting on it. It is ``None`` for anything else
    (a file from the desktop, text selected on the page). ``keyboard`` says the drag is made with the keys.
    ``dropped`` is set on ``on_dragend`` only: whether it was dropped on one of the page's drop targets (an
    element with ``on_drop``).
    """

    item: Annotated[str, Field(strict=True, max_length=MAX_ITEM_LENGTH)] | None = None
    keyboard: bool = False
    dropped: bool | None = None


# The payload class each event sends in ``data``; events not listed here send no typed payload.
DATA_FOR_EVENT: dict[str, type[EventData]] = {
    **dict.fromkeys(("click", "pointerdown", "pointerup", "pointermove", "pointercancel"), Pointer),
    **dict.fromkeys(("pointerenter", "pointerleave"), Pointer),
    **dict.fromkeys(("keydown", "keyup", "enter"), KeyPress),
    "scroll": Scroll,
    **dict.fromkeys(("touchstart", "touchmove", "touchend", "touchcancel"), Touch),
    **dict.fromkeys(("dragstart", "dragover", "drop", "dragend"), Drag),
}
