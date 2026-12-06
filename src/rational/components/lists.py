"""Long lists: ``VirtualList`` renders only the rows in view."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any

from ..component import Component
from ..concurrency import maybe_await
from ..eventdata import Scroll
from ..rendering import h
from ..state import State
from ..styling import Style
from ..styling.style import merge

# Firefox stops an element growing at about 17.9 million pixels (Chromium and WebKit at about 33.5 million):
# rows past that could never be scrolled to.
MAX_LIST_PIXELS = 16_000_000

SCROLLER = Style(
    overflow_y="auto",
    border=True,
    border_radius="md",
    background="surface",
    # Without "overflow-anchor: none", a browser that sees the spacer above grow moves the view down by as much,
    # which reports a new position, which grows the spacer again: the list runs to its end by itself.
    raw={"overscroll-behavior": "contain", "overflow-anchor": "none"},
)
ROWS = Style(margin=0, padding=0, list_style="none")
SPACER = Style(display="block")


class VirtualList(Component):
    """A list of thousands of rows that renders only the rows in view, and a screenful more on each side.

    Every row is ``row_height`` pixels tall, so the list knows where each one goes without measuring. The
    rows come from ``rows``, a list or any sequence that can be sliced, or from ``load(start, stop)`` with
    ``count`` the number of rows in all: a function, plain or ``async``, that returns the rows from ``start``
    up to (not including) ``stop``, as a database query with an offset and a limit would. ``render_row``
    turns one row into what is shown::

        VirtualList(rows=self.lines, render_row=Text, row_height=24, label="Log")
        VirtualList(count=total, load=self.people_between, render_row=self.person, row_height=48, label="People")

    The list is a box ``height`` pixels tall that scrolls, and that the keyboard can scroll too: it can be
    focused, and its name for screen readers is ``label``. As it scrolls, the browser tells the server where
    it is (at most every 0.1 s, and the newest position is never lost), and the server sends the rows now in
    view. ``overscan`` rows on each side (default: as many as fit in the box) keep a steady scroll from showing
    empty space. Screen readers hear a list of ``count`` items, each with its position.

    Raises:
        ValueError: neither ``rows`` nor ``count`` and ``load`` are given, or both are; a size is not positive;
            or the list would be taller than browsers allow (16 million pixels: ``count`` × ``row_height``).
    """

    rows: Sequence[Any] | None = None
    count: int | None = None
    load: Callable[[int, int], Any] | None = None
    render_row: Callable[[Any], Any]
    row_height: int
    label: str
    height: int = 400
    overscan: int | None = None

    first = State(0)  # the first row in view, as the last scroll reported it

    def __init__(self, *children: Any, **props: Any) -> None:
        super().__init__(*children, **props)
        if (self.rows is None) == (self.load is None) or (self.load is not None) != (self.count is not None):
            raise ValueError("VirtualList takes rows=, or count= with load=")
        if self.row_height < 1 or self.height < 1 or (self.overscan is not None and self.overscan < 0):
            raise ValueError("VirtualList needs a row_height and a height of at least one pixel, and overscan >= 0")
        if self.total * self.row_height > MAX_LIST_PIXELS:
            raise ValueError(
                f"VirtualList of {self.total} rows of {self.row_height} px is taller than browsers allow "
                f"({MAX_LIST_PIXELS:,} px); page through the rows instead (DataGrid)"
            )

    @property
    def total(self) -> int:
        """The number of rows in all."""
        return max(len(self.rows) if self.rows is not None else self.count or 0, 0)

    def scrolled(self, scroll: Scroll) -> None:
        """Remember the first row in view when the browser reports a scroll."""
        self.first = int(scroll.top // self.row_height)

    async def render(self) -> Any:
        """The rows now in view, plus ``overscan`` on each side, in a scrolling box; from ``rows`` or ``load``."""
        total, rh = self.total, self.row_height
        per_screen = max(1, math.ceil(self.height / rh))
        extra = per_screen if self.overscan is None else self.overscan
        first = min(max(self.first, 0), max(total - per_screen, 0))
        start = max(0, first - extra)
        stop = min(total, first + per_screen + extra)
        if self.rows is not None:
            window = list(self.rows[start:stop])
        else:
            assert self.load is not None
            window = list(await maybe_await(self.load(start, stop)))[: stop - start]
        row = Style(height=rh, overflow="hidden")
        items = [
            h(
                "li",
                self.render_row(item),
                key=f"row-{start + i}",
                aria_posinset=start + i + 1,
                aria_setsize=total,
                style=row,
            )
            for i, item in enumerate(window)
        ]
        stop = start + len(items)
        return h(
            "div",
            # Spacers stand in for the rows above and below the window, so the scrollbar has the list's whole
            # length. Their height is an attribute, not a style, which a strict Content-Security-Policy allows.
            # A new height is a new element: WebKit does not lay an svg out again when its height changes.
            h(
                "svg",
                key=f"above-{start}",
                aria_hidden="true",
                focusable="false",
                width=1,
                height=start * rh,
                style=SPACER,
            ),
            h("ul", *items, role="list", style=ROWS),
            h(
                "svg",
                key=f"below-{stop}",
                aria_hidden="true",
                focusable="false",
                width=1,
                height=(total - stop) * rh,
                style=SPACER,
            ),
            role="region",
            aria_label=self.label,
            tabindex=0,
            on_scroll=self.scrolled,
            style=merge(SCROLLER, Style(height=self.height)),
        )
