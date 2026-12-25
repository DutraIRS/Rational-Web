"""``SortableList`` inside a client component: the same list, running in the browser.

``SortableList(...)`` written in a client component's ``render()`` is this class, on the server's first paint and
in the browser, so its moves need no server. It behaves as :class:`~rational.components.sortable.SortableList`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..client.component import ClientComponent
from ..rendering import h
from .sortable import ROWS, sortable_row


class ClientSortableList(ClientComponent):
    """:class:`~rational.components.sortable.SortableList` for client components (created for you there)."""

    items: list[Any]
    item_key: Callable[[Any], str]
    render_item: Callable[[Any], Any]
    on_reorder: Callable[[list[str]], Any]
    label: str
    item_label: Callable[[Any], str] | None = None

    def keys(self) -> list[str]:
        """The key of every item, in the current order."""
        return [str(self.item_key(item)) for item in self.items]

    def move(self, key: str, to: int) -> None:
        """Move the row ``key`` to position ``to`` (from 0), and tell ``on_reorder`` if the order changed."""
        keys = self.keys()
        if key not in keys or to < 0 or to >= len(keys):
            return  # not one of ours: a drag from elsewhere on the page
        order = [k for k in keys if k != key]
        order.insert(to, key)
        if order != keys:
            self.on_reorder(order)

    def dropped(self, drag: dict[str, Any], to: int) -> None:
        """A row dropped on the row at ``to`` takes its place."""
        if drag["item"] is not None:
            self.move(str(drag["item"]), to)

    def row(self, item: Any, key: str, index: int, total: int) -> Any:
        """The row of ``item``. Whether it is ``named`` decides its attributes, so it cannot wait for the browser."""
        first = "true" if index == 0 else None
        last = "true" if index == total - 1 else None
        up = lambda: self.move(key, index - 1)  # noqa: E731
        down = lambda: self.move(key, index + 1)  # noqa: E731
        drop = lambda drag: self.dropped(drag, index)  # noqa: E731
        content = self.render_item(item)
        if self.item_label is None:
            name = self.t("rw.sortable.item", position=index + 1)
            up_label, down_label = self.t("rw.sortable.move_up", item=name), self.t("rw.sortable.move_down", item=name)
            return sortable_row(
                content, key, None, first, last, up_label, down_label, on_up=up, on_down=down, on_drop=drop
            )
        name = self.item_label(item)
        up_label, down_label = self.t("rw.sortable.move_up", item=name), self.t("rw.sortable.move_down", item=name)
        return sortable_row(content, key, name, first, last, up_label, down_label, on_up=up, on_down=down, on_drop=drop)

    def render(self) -> Any:
        """The list: one row per item, in the order given."""
        keys = self.keys()
        seen = {}
        for each in keys:
            if each in seen:
                raise ValueError("SortableList needs a different item_key for every item")
            seen[each] = True
        total = len(self.items)
        rows = [self.row(item, keys[index], index, total) for index, item in enumerate(self.items)]
        return h("ul", *rows, role="list", aria_label=self.label, style=ROWS)
