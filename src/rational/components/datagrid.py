"""``DataGrid``: a table of one server-loaded page of rows, with sortable columns, paging and selection.

The server holds the data and does the work. The grid shows the rows it is given and, when the user sorts
or turns the page, calls your handler with the new sort or page number; you load that page (with
``Repository.page``, say) and render again. Nothing is sorted or sliced in the browser, and nothing the browser
sends is trusted: ``grid_view`` turns a sort or page that came from a URL into one that is allowed.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from ..messages import render_text
from ..rendering.builder import h
from ..rendering.nodes import Node
from ..styling.style import Style, merge
from ._handlers import forwarding, toggling
from .basic import Button
from .overlay import CELL, HEAD_CELL, TABLE, TABLE_WRAP

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100

_KEY = re.compile(r"[A-Za-z_]\w*\Z")

SORT_BUTTON = Style(
    display="inline-flex",
    align="center",
    gap="xs",
    padding=0,
    border="0",
    background="transparent",
    color="on_surface",
    font_family="inherit",
    font_size="inherit",
    font_weight="inherit",
    line_height="inherit",
    cursor="pointer",
    hover=Style(color="primary"),
)
# The header's own colour: muted is too faint on the header's surface_alt in some light themes.
SORT_MARK = Style(font_size="xs", width="1em", text_align="center")
ROW = Style(hover=Style(background="surface_alt"))
# As strong as the tint can be with a link in the row still at 4.5:1 in every theme.
ROW_SELECTED = Style(background="color-mix(in srgb, var(--rw-color-primary) 6%, var(--rw-color-surface))")
SELECT_CELL = Style(width=1, padding_right=0)
CHECKBOX = Style(width=18, height=18, margin=0, raw={"accent-color": "var(--rw-color-primary)"})
PAGER = Style(display="flex", justify="space-between", align="center", gap="md", wrap=True, padding_top="sm")
PAGER_BUTTONS = Style(display="flex", gap="sm")
UNAVAILABLE = Style(opacity=0.55, cursor="not-allowed")
ALIGNS = {"left": "left", "right": "right", "center": "center"}


@dataclass(frozen=True)
class GridColumn:
    """One column of a ``DataGrid``.

    ``key`` names the row's attribute or mapping key that holds the value, and is what ``sort`` refers to. It
    is a plain identifier, so it can sit in a URL. ``render`` turns the row into the cell's content when
    plain text is not enough. Only a column with ``sortable=True`` can be sorted by.

    Raises:
        ValueError: ``key`` is not an identifier (letters, digits and ``_``, not starting with a digit).
    """

    key: str
    header: str
    sortable: bool = False
    render: Callable[[Any], Any] | None = None
    align: Literal["left", "right", "center"] = "left"

    def __post_init__(self) -> None:
        if not _KEY.match(self.key):
            raise ValueError(f"column key {self.key!r} must be an identifier (letters, digits and '_')")
        if self.align not in ALIGNS:
            raise ValueError(f"unknown column alignment {self.align!r}; use one of {sorted(ALIGNS)}")


@dataclass(frozen=True)
class GridView:
    """Which page of rows to load: ``page`` (from 1), ``page_size``, and ``sort`` (a column key) or ``None``."""

    page: int
    page_size: int
    sort: str | None = None
    descending: bool = False

    @property
    def offset(self) -> int:
        """How many rows come before this page."""
        return (self.page - 1) * self.page_size

    @property
    def sort_text(self) -> str | None:
        """The sort as ``DataGrid(sort=...)`` and URLs write it: ``"name"``, or ``"-name"`` when descending."""
        return None if self.sort is None else ("-" if self.descending else "") + self.sort

    def order_by(self, model: Any) -> Any:
        """The ``order_by`` for ``Repository.page``: this sort, then the primary key so that pages never overlap.

        Returns ``None`` without a sort, which orders by primary key. Needs SQLAlchemy, like ``Repository``.
        """
        if self.sort is None:
            return None
        from sqlalchemy import inspect

        column = getattr(model, self.sort)
        keys: Any = inspect(model).primary_key
        return (column.desc() if self.descending else column.asc(), *keys)


def grid_view(
    columns: Sequence[GridColumn],
    *,
    page: Any = 1,
    page_size: Any = DEFAULT_PAGE_SIZE,
    sort: Any = None,
    default_sort: str | None = None,
    max_page_size: int = MAX_PAGE_SIZE,
) -> GridView:
    """The page, size and sort to load, from values that may have come straight from a URL.

    Nothing here raises for bad input; the user's mistake or forgery just gives the default. ``page`` is a whole
    number from 1, ``page_size`` is from 1 to ``max_page_size``, and ``sort`` (``"name"`` or ``"-name"``) must
    name a column declared with ``sortable=True``, else ``default_sort`` (written the same way) is used.
    """
    sortable = {c.key for c in columns if c.sortable}
    key, descending = _parse_sort(sort, sortable)
    if key is None:
        key, descending = _parse_sort(default_sort, sortable)
    size = _whole(page_size, DEFAULT_PAGE_SIZE)
    return GridView(
        page=max(1, _whole(page, 1)),
        page_size=min(max(1, size), max_page_size),
        sort=key,
        descending=descending,
    )


def _whole(value: Any, default: int) -> int:
    """``value`` as an ``int`` if it is a whole number of at most nine digits (or its digits), else ``default``."""
    if isinstance(value, bool):
        return default
    if isinstance(value, str) and re.fullmatch(r"-?\d{1,9}", value.strip()):
        return int(value)
    if isinstance(value, int) and abs(value) < 10**9:
        return value
    return default


def _parse_sort(text: Any, sortable: Collection[str]) -> tuple[str | None, bool]:
    if not isinstance(text, str):
        return None, False
    descending = text.startswith("-")
    key = text[1:] if descending else text
    return (key, descending) if key in sortable else (None, False)


def _cell_value(row: Any, key: str) -> Any:
    return row.get(key) if isinstance(row, Mapping) else getattr(row, key, None)


def _row_key_of(row: Any, row_key: str | Callable[[Any], str | int]) -> str | int:
    return row_key(row) if callable(row_key) else _cell_value(row, row_key)


def _sort_button(column: GridColumn, current: GridView, on_sort: Callable[[str], Any]) -> Node:
    ascending_now = current.sort == column.key and not current.descending
    target = ("-" if ascending_now else "") + column.key
    mark = "↕" if current.sort != column.key else ("▼" if current.descending else "▲")
    return h(
        "button",
        column.header,
        h("span", mark, aria_hidden="true", style=SORT_MARK),
        type="button",
        on_click=forwarding(on_sort, target),
        style=SORT_BUTTON,
    )


def _heading(column: GridColumn, current: GridView, on_sort: Callable[[str], Any] | None) -> Node:
    sorted_here = current.sort == column.key
    if column.sortable and on_sort is None:
        raise ValueError(f"column {column.key!r} is sortable, so DataGrid needs on_sort=")
    content = _sort_button(column, current, on_sort) if column.sortable and on_sort is not None else column.header
    return h(
        "th",
        content,
        scope="col",
        aria_sort=("descending" if current.descending else "ascending") if sorted_here else None,
        key=f"col-{column.key}",
        style=merge(HEAD_CELL, Style(text_align=column.align)),
    )


def _checkbox(label: str, checked: bool, on_change: Callable[..., Any]) -> Node:
    return h("input", type="checkbox", checked=checked, aria_label=label, on_change=on_change, style=CHECKBOX)


def _content(row: Any, column: GridColumn) -> Any:
    """What goes in a cell: what ``render`` returns, or the value as text (``None`` is an empty cell)."""
    if column.render is not None:
        return column.render(row)
    value = _cell_value(row, column.key)
    return "" if value is None else str(value)


def _row_label(row: Any, columns: Sequence[GridColumn], key: str | int) -> str:
    text = str(_cell_value(row, columns[0].key) or "") if columns else ""
    return text or str(key)


def _body_row(
    row: Any,
    key: str | int,
    columns: Sequence[GridColumn],
    selection: tuple[set[Any], Callable[[set[Any]], Any]] | None,
) -> Node:
    cells = []
    if selection is not None:
        chosen, on_select = selection
        cells.append(
            h(
                "td",
                _checkbox(
                    render_text("rw.grid.select_row", row=_row_label(row, columns, key)),
                    key in chosen,
                    toggling(on_select, lambda on: (chosen | {key}) if on else (chosen - {key})),
                ),
                style=merge(CELL, SELECT_CELL),
            )
        )
    cells.extend(
        h("td", _content(row, column), style=merge(CELL, Style(text_align=column.align))) for column in columns
    )
    picked = selection is not None and key in selection[0]
    style = merge(ROW, ROW_SELECTED if picked else None)
    return h("tr", *cells, key=f"row-{key}", data_rw_selected=True if picked else None, style=style)


def _select_all(page_keys: set[Any], selection: tuple[set[Any], Callable[[set[Any]], Any]]) -> Node:
    chosen, on_select = selection
    box = _checkbox(
        render_text("rw.grid.select_all"),
        bool(page_keys) and page_keys <= chosen,
        toggling(on_select, lambda on: (chosen | page_keys) if on else (chosen - page_keys)),
    )
    return h("th", box, scope="col", style=merge(HEAD_CELL, SELECT_CELL))


def _summary(view: GridView, count: int, total: int, pages: int, loading: bool) -> str:
    if loading:
        return render_text("rw.grid.loading")
    if total == 0:
        return render_text("rw.grid.no_rows")
    if count == 0:
        return render_text("rw.grid.no_rows_on_page", page=view.page, pages=pages)
    first = view.offset + 1
    last = first + count - 1
    return render_text("rw.grid.rows", first=first, last=last, count=total, page=view.page, pages=pages)


def _pager_button(key: Literal["previous", "next"], target: int | None, on_page: Callable[[int], Any] | None) -> Node:
    label = render_text("rw.grid.previous" if key == "previous" else "rw.grid.next")
    if target is None or on_page is None:  # still focusable, so a keyboard user does not lose their place
        return Button(label, variant="outline", size="sm", aria_disabled="true", style=UNAVAILABLE, key=key)
    return Button(label, variant="outline", size="sm", on_click=forwarding(on_page, target), key=key)


def _pager(
    caption: str, view: GridView, summary: str, total: int, pages: int, on_page: Callable[[int], Any] | None
) -> Node:
    if pages > 1 and on_page is None:
        raise ValueError(f"{total} rows make {pages} pages, so DataGrid needs on_page=")
    previous = min(view.page - 1, pages) if view.page > 1 else None
    following = view.page + 1 if view.page < pages else None
    buttons = (
        h(
            "div",
            _pager_button("previous", previous, on_page),
            _pager_button("next", following, on_page),
            style=PAGER_BUTTONS,
        )
        if pages > 1
        else None
    )
    return h(
        "nav",
        h(
            "p",
            summary,
            aria_live="polite",
            aria_atomic="true",
            style=Style(font_size="sm", color="muted"),
        ),
        buttons,
        aria_label=render_text("rw.grid.pages", caption=caption),
        style=PAGER,
    )


def DataGrid(
    columns: Sequence[GridColumn],
    rows: Sequence[Any],
    *,
    caption: str,
    total: int | None = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    sort: str | None = None,
    on_sort: Callable[[str], Any] | None = None,
    on_page: Callable[[int], Any] | None = None,
    row_key: str | Callable[[Any], str | int] = "id",
    selected: Collection[Any] = (),
    on_select: Callable[[set[Any]], Any] | None = None,
    loading: bool = False,
    empty: Any = None,
    max_page_size: int = MAX_PAGE_SIZE,
    style: Style | None = None,
    key: str | int | None = None,
    **attrs: Any,
) -> Node:
    """A table of one page of ``rows`` that the server loaded, with sortable columns, paging and row selection.

    Follows the WAI-ARIA Authoring Practices *Table* pattern with the *Sortable Table* example: a real
    ``<table>`` whose sortable headers hold a button (Tab to it, Enter or Space sorts) and whose sorted column
    has ``aria-sort``. It is not a ``role="grid"``: cells are not a keyboard-navigated widget, so there is no
    cell focus to manage. The paging bar is a ``nav`` with Previous and Next buttons, and a polite live region
    announces the rows now shown. The scrolling region is focusable, so a wide table can be scrolled by keyboard.

    ``rows`` are the page's rows (mappings or objects), ``total`` the number of rows in all pages (default:
    ``len(rows)``), ``page`` the page shown, from 1. ``sort`` is a column key, ``"-key"`` for descending. Write
    the three to state and load the page in the handlers::

        view = grid_view(COLUMNS, page=self.page, sort=self.sort, default_sort="name")
        paged = await notes.page(page=view.page, size=view.page_size, order_by=view.order_by(Note))
        DataGrid(COLUMNS, paged.items, total=paged.total, page=view.page, page_size=view.page_size,
                 sort=view.sort_text, on_sort=self.sort_by, on_page=self.go_to)

    ``on_sort`` receives the new sort (a click flips ascending and descending), ``on_page`` the new page number,
    ``on_select`` the new set of selected row keys (rows on other pages stay in it). A row's key is its ``row_key``
    attribute or whatever the function returns. They get what the grid worked out, never a value the browser sent.

    The grid does not trust ``sort``, ``page`` or ``rows``: a ``sort`` that is not a declared sortable column is
    ignored, and more rows than ``page_size`` (at most ``max_page_size``) are refused. Get both from
    ``grid_view``. ``loading=True`` marks the table busy (``aria-busy``), dims the rows and announces it.
    ``empty`` is what an empty table shows (default: "Nothing to show"). The grid's own words (that one, the
    summary, Previous and Next, the selection labels) are in the visitor's language when the app translates
    the ``rw.grid.*`` messages.

    Raises:
        ValueError: ``columns`` is empty, ``rows`` has more than one page of rows or repeats a row key,
            a sortable column has no ``on_sort``, or there is more than one page and no ``on_page``.
    """
    if not columns:
        raise ValueError("DataGrid needs at least one column")
    view = grid_view(columns, page=page, page_size=page_size, sort=sort, max_page_size=max_page_size)
    if len(rows) > view.page_size:
        raise ValueError(f"DataGrid shows one page at a time: {len(rows)} rows for page_size={view.page_size}")
    keys = [_row_key_of(row, row_key) for row in rows]
    if len(set(keys)) != len(keys):
        raise ValueError("DataGrid needs a unique key for every row (row_key=)")
    count = len(rows)
    total = count if total is None else max(total, 0)
    pages = max(1, -(-total // view.page_size))
    chosen = set(selected)
    selection = (chosen, on_select) if on_select is not None else None
    head_cells = [_heading(column, view, on_sort) for column in columns]
    if selection is not None:
        head_cells.insert(0, _select_all(set(keys), selection))
    body = [_body_row(row, rk, columns, selection) for row, rk in zip(rows, keys, strict=True)]
    if not body:
        message = (
            render_text("rw.grid.loading") if loading else render_text("rw.grid.empty") if empty is None else empty
        )
        body = [
            h(
                "tr",
                h("td", message, colspan=len(head_cells), style=merge(CELL, Style(text_align="center", color="muted"))),
            )
        ]
    table = h(
        "table",
        h("caption", caption, class_="rw-sr-only"),
        h("thead", h("tr", *head_cells)),
        h("tbody", *body, style=Style(opacity=0.55) if loading else None),
        aria_busy="true" if loading else None,
        style=TABLE,
    )
    scroller = h("div", table, role="region", aria_label=caption, tabindex=0, style=TABLE_WRAP)
    return h(
        "div",
        scroller,
        _pager(caption, view, _summary(view, count, total, pages, loading), total, pages, on_page),
        key=key,
        data_rw_grid=True,
        style=merge(Style(display="flex", direction="column", gap="sm", min_width=0), style),
        **attrs,
    )
