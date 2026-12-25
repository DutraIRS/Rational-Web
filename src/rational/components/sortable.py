"""``SortableList``: a list the visitor puts in order, with the mouse, the keyboard or a finger."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from .._tracking import dom_id
from ..component import Component
from ..concurrency import maybe_await
from ..eventdata import Drag
from ..messages import render_text
from ..rendering import h
from ..styling import Style
from .basic import Button

ROWS = Style(margin=0, padding=0, list_style="none", display="flex", direction="column", gap="xs")
ROW = Style(
    display="flex", align="center", gap="sm", padding="sm", border=True, border_radius="md", background="surface"
)
GROW = Style(grow=1)


def sortable_row(
    content: Any,
    key: str,
    name: str | None,
    first: str | None,
    last: str | None,
    up_label: str,
    down_label: str,
    *,
    on_up: Callable[..., Any],
    on_down: Callable[..., Any],
    on_drop: Callable[..., Any],
) -> Any:
    """One row: the item, a place to drop another row on, and its Move buttons.

    A screen reader reads ``name`` for the row (from ``item_label``), or without one what the row shows; its buttons,
    which then say only the position, are described by it. ``first`` and ``last`` are ``"true"`` for a row that
    cannot go up or down: that button stays focusable, so who pressed it does not lose their place.
    """
    content_id = dom_id("row") if name is None else None
    return h(
        "li",
        h("div", content, id=content_id, style=GROW),
        Button(
            "↑",
            on_click=on_up,
            variant="ghost",
            size="sm",
            aria_disabled=first,
            aria_label=up_label,
            aria_describedby=content_id,
        ),
        Button(
            "↓",
            on_click=on_down,
            variant="ghost",
            size="sm",
            aria_disabled=last,
            aria_label=down_label,
            aria_describedby=content_id,
        ),
        key=key,
        drag=key,
        on_drop=on_drop,
        aria_label=name,  # what is heard during a drag, without the buttons' arrows
        aria_labelledby=content_id,
        style=ROW,
    )


class SortableList(Component):
    """A list whose rows the visitor puts in order: drag a row onto another, or press its Move buttons.

    ``items`` are the rows, in their current order, and ``item_key(item)`` names each one (a text, unique in
    the list). ``render_item`` turns a row into what is shown. When the visitor moves a row,
    ``on_reorder(keys)`` is called with every key in the new order; the list does not reorder itself, so the
    handler saves the order and the page renders ``items`` again::

        SortableList(items=self.tasks, item_key=lambda t: str(t.id), render_item=self.task_row,
                     on_reorder=self.reordered, label="Tasks")

    In a client component, the same call makes a list that runs in the browser: its moves need no server.

    A row dropped on another takes its place. With the keyboard, a row is picked up with Space, moved through
    the rows with the arrow keys and dropped with Space (see the events guide), and every row also has a Move
    up and a Move down button, which is the way on a touch screen. The buttons' names say which row they
    move: ``item_label(item)`` if given, else its position, and a screen reader then adds what the row shows.
    What the browser says was dragged is checked against the keys, so a forged drop changes nothing.

    Raises:
        ValueError: two items have the same key.
    """

    items: Sequence[Any]
    item_key: Callable[[Any], str]
    render_item: Callable[[Any], Any]
    on_reorder: Callable[[list[str]], Any]
    label: str
    item_label: Callable[[Any], str] | None = None

    def __new__(cls, *children: Any, **props: Any) -> Any:
        """In a client component's ``render()``, the list that runs in the browser (``ClientSortableList``)."""
        from .._tracking import current_frame

        frame = current_frame.get()
        if cls is SortableList and frame is not None and getattr(frame.component, "_rw_client", False):
            return cls._rw_client_twin()(*children, **props)
        return super().__new__(cls)

    @staticmethod
    def _rw_client_twin() -> type:
        """The class client code creates for ``SortableList(...)``."""
        from .client_sortable import ClientSortableList

        return ClientSortableList

    def __init__(self, *children: Any, **props: Any) -> None:
        super().__init__(*children, **props)
        keys = self.keys()
        if len(set(keys)) != len(keys):
            raise ValueError("SortableList needs a different item_key for every item")

    def keys(self) -> list[str]:
        """The key of every item, in the current order."""
        return [str(self.item_key(item)) for item in self.items]

    async def move(self, key: str, to: int) -> None:
        """Move the row ``key`` to position ``to`` (from 0), and tell ``on_reorder`` if the order changed."""
        keys = self.keys()
        if key not in keys or not 0 <= to < len(keys):
            return  # not one of ours: a drag from elsewhere on the page, or a forged event
        order = [k for k in keys if k != key]
        order.insert(to, key)
        if order != keys:
            await maybe_await(self.on_reorder(order))

    def row(self, item: Any, index: int, total: int) -> Any:
        """The row of ``item``, with what its buttons and a drop do."""
        key = str(self.item_key(item))
        name = self.item_label(item) if self.item_label else render_text("rw.sortable.item", position=index + 1)

        async def dropped(drag: Drag) -> None:
            if drag.item is not None:
                await self.move(drag.item, index)

        async def up() -> None:
            await self.move(key, index - 1)

        async def down() -> None:
            await self.move(key, index + 1)

        return sortable_row(
            self.render_item(item),
            key,
            name if self.item_label else None,
            "true" if index == 0 else None,
            "true" if index == total - 1 else None,
            render_text("rw.sortable.move_up", item=name),
            render_text("rw.sortable.move_down", item=name),
            on_up=up,
            on_down=down,
            on_drop=dropped,
        )

    def render(self) -> Any:
        """The list: one row per item, in the order given."""
        total = len(self.items)
        return h(
            "ul",
            *[self.row(item, i, total) for i, item in enumerate(self.items)],
            role="list",
            aria_label=self.label,
            style=ROWS,
        )
