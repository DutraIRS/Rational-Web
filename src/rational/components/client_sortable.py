"""``SortableList`` inside a client component: the same list, running in the browser.

``SortableList(...)`` written in a client component's ``render()`` is this class, on the server's first paint and
in the browser, so its moves need no server. It behaves as :class:`~rational.components.sortable.SortableList`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..client.component import ClientComponent
from ..rendering import h
from .basic import Button
from .sortable import GROW, ROW, ROWS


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

    def render(self) -> Any:
        """The list: one row per item, in the order given."""
        keys = self.keys()
        seen = {}
        for each in keys:
            if each in seen:
                raise ValueError("SortableList needs a different item_key for every item")
            seen[each] = True
        total = len(self.items)
        rows = []
        for index, item in enumerate(self.items):
            key = keys[index]
            if self.item_label is not None:
                name = self.item_label(item)
            else:
                name = self.t("rw.sortable.item", position=index + 1)
            rows.append(
                h(
                    "li",
                    h("div", self.render_item(item), style=GROW),
                    Button(
                        "↑",
                        on_click=lambda key=key, index=index: self.move(key, index - 1),
                        variant="ghost",
                        size="sm",
                        disabled=index == 0,
                        aria_label=self.t("rw.sortable.move_up", item=name),
                    ),
                    Button(
                        "↓",
                        on_click=lambda key=key, index=index: self.move(key, index + 1),
                        variant="ghost",
                        size="sm",
                        disabled=index == total - 1,
                        aria_label=self.t("rw.sortable.move_down", item=name),
                    ),
                    key=key,
                    drag=key,
                    on_drop=lambda drag, index=index: self.dropped(drag, index),
                    aria_label=name,
                    style=ROW,
                )
            )
        return h("ul", *rows, role="list", aria_label=self.label, style=ROWS)
