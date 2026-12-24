"""An event runs the handler it was sent for, on the row it was sent for, or nothing: never another row's."""

import dataclasses
import logging
import types
import uuid
from collections import Counter
from functools import partial
from typing import NamedTuple

import pytest

from rational import App, Button, Column, Component, Input, Page, RadioGroup, State, Text, h
from rational.handlers import Handler, Handlers
from rational.testing import TestClient


class Item:
    """A row that is an object, as from a database."""

    def __init__(self, id, title):
        self.id, self.title = id, title


class Opaque:
    """A row that says nothing about itself."""

    __slots__ = ("title",)

    def __init__(self, title):
        self.title = title


@dataclasses.dataclass(slots=True)
class Slotted:
    id: int
    title: str


@dataclasses.dataclass
class Draft:
    title: str


class Row(NamedTuple):
    id: int
    title: str


NAMES = ("a", "b", "c", "d")


def click_id(page, label):
    return page.find(label, "click").attrs["data-rw-on-click"]


def open_rows(rows, button, *, debug=False):
    """A page that lists ``rows``, each with a "Delete" from ``button(page, row, index)``; and what was deleted."""
    app, deleted = App(debug=debug), []

    @app.page("/")
    class Home(Page):
        rows_ = State(factory=lambda: list(rows))
        clicks = State(0)

        def delete(self, row):
            deleted.append(row)
            self.rows_ = [r for r in self.rows_ if title(r) != title(row)]

        def delete_id(self, row_id):
            self.delete(next(r for r in self.rows_ if title(r) == title(row_id)))

        def redraw(self):
            self.clicks += 1

        def render(self):
            return Column(
                Text(str(self.clicks)),
                [h("li", h("span", title(r)), button(self, r, i)) for i, r in enumerate(self.rows_)],
                Button("Redraw", on_click=self.redraw),
            )

    return TestClient(app).open("/"), deleted


def title(row):
    if isinstance(row, (str, int, uuid.UUID)):
        return str(row)
    return row["title"] if isinstance(row, dict) else row.title


def row_button(page, number):
    return page.dom.find_all("li")[number].find_all("button")[0].get("data-rw-on-click")


def by_default(page, row, i):
    return Button("Delete", on_click=lambda row=row: page.delete(row))


def by_closure(page, row, i):
    return Button("Delete", on_click=lambda: page.delete(row))


def by_partial(page, row, i):
    return Button("Delete", on_click=partial(page.delete, row))


def by_event(page, row, i):
    def clicked():
        page.delete(row)

    return Button("Delete", on_click=clicked)


KINDS = {
    "text": lambda n: n,
    "dict with id": lambda n: {"id": NAMES.index(n), "title": n, "liked": False},
    "dict": lambda n: {"title": n},
    "object with id": lambda n: Item(NAMES.index(n), n),
    "slots": lambda n: Slotted(NAMES.index(n), n),
    "dataclass": Draft,
    "named tuple": lambda n: Row(NAMES.index(n), n),
    "uuid": lambda n: uuid.uuid5(uuid.NAMESPACE_DNS, n),
}


@pytest.mark.parametrize("button", [by_default, by_closure, by_partial, by_event])
@pytest.mark.parametrize("make", KINDS.values(), ids=KINDS)
@pytest.mark.parametrize("names", [NAMES[:3], NAMES[:2], NAMES[:1]], ids=["3 rows", "2 rows", "1 row"])
def test_a_second_click_on_a_row_that_is_gone_runs_nothing(names, make, button):
    page, deleted = open_rows([make(name) for name in names], button)
    first = row_button(page, 0)
    page.fire(first, {})
    assert page.fire(first, {}, check=False)["error"]["code"] == "stale"
    assert [title(row) for row in deleted] == [title(make("a"))]


@pytest.mark.parametrize("button", [by_default, by_closure, by_partial])
@pytest.mark.parametrize("make", KINDS.values(), ids=KINDS)
def test_a_click_on_a_row_that_moved_reaches_that_row(make, button):
    page, deleted = open_rows([make(name) for name in NAMES], button)
    first, last = row_button(page, 0), row_button(page, 3)
    page.fire(first, {})
    page.fire(last, {})
    assert [title(row) for row in deleted] == [title(make("a")), title(make("d"))]


def test_rows_with_a_key_need_nothing_else():
    app, deleted = App(), []

    @app.page("/")
    class Home(Page):
        rows = State(factory=lambda: [Opaque("a"), Opaque("b"), Opaque("c.~1")])

        def delete(self, row):
            deleted.append(row.title)
            self.rows = [r for r in self.rows if r is not row]

        def render(self):
            return Column(
                h("p", Button(f"Delete {r.title}", on_click=lambda r=r: self.delete(r)), key=r.title) for r in self.rows
            )

    page = TestClient(app).open("/")
    first, last = click_id(page, "Delete a"), click_id(page, "Delete c.~1")
    page.fire(first, {})
    assert "error" in page.fire(first, {}, check=False)
    page.fire(last, {})
    assert deleted == ["a", "c.~1"]


def test_a_button_that_another_one_replaced_does_not_run_the_other():
    app, ran = App(), []

    @app.page("/")
    class Home(Page):
        following = State(False)
        extra = State(False)

        def follow(self):
            ran.append("follow")
            self.following = True

        def unfollow(self):
            ran.append("unfollow")
            self.following = False

        def more(self):
            self.extra = True

        def clear(self):
            ran.append("clear")

        def render(self):
            return Column(
                Button("Unfollow", on_click=self.unfollow)
                if self.following
                else Button("Follow", on_click=self.follow),
                Button("Extra", on_click=lambda: ran.append("extra")) if self.extra else None,
                Button("Clear", on_click=self.clear),
                Button("More", on_click=self.more),
            )

    page = TestClient(app).open("/")
    follow, clear = click_id(page, "Follow"), click_id(page, "Clear")
    page.fire(follow, {})
    assert "error" in page.fire(follow, {}, check=False)  # a double click does not follow and unfollow
    page.click("More")
    page.fire(clear, {})  # its number changed, and it is still the same button
    assert ran == ["follow", "clear"]


def test_what_a_handler_captured_may_change_while_a_click_is_on_its_way():
    """Typing and clicking at once: the click was sent for the text before the last key press."""
    app, added = App(), []

    @app.page("/")
    class Home(Page):
        text = State("")
        counts = State(factory=lambda: {1: 0, 2: 0})

        def typed(self, text: str):
            self.text = text

        def count(self, item_id, count):
            self.counts = {**self.counts, item_id: count}

        def render(self):
            return Column(
                Input("Text", on_input=self.typed),
                Button("Add", on_click=lambda text=self.text: added.append(text)),
                [
                    Button(f"+{i}", on_click=lambda item_id=i, n=n: self.count(item_id, n + 1))
                    for i, n in self.counts.items()
                ],
                Text(str(self.counts)),
            )

    page = TestClient(app).open("/")
    add, more = click_id(page, "Add"), click_id(page, "+2")
    page.input("Text", "milk")
    page.fire(add, {})
    assert added == ["milk"]
    page.fire(more, {})
    page.fire(more, {})  # the row is known by its id, so the second click adds to what the first one made
    assert "{1: 0, 2: 2}" in page.text


def test_a_fields_event_does_not_land_in_the_field_that_took_its_place():
    app = App()

    @app.page("/")
    class Home(Page):
        more = State(False)
        a = State("")
        b = State("")
        size = State("s")

        def show(self):
            self.more = True

        def render(self):
            return Column(
                Input("A", bind=self.bind("a")) if self.more else None,
                Input("B", bind=self.bind("b")),
                RadioGroup("Size", ["s", "m", *(["l"] if self.more else [])], bind=self.bind("size")),
                Button("More", on_click=self.show),
                Text(f"a={self.a} b={self.b} size={self.size}"),
            )

    page = TestClient(app).open("/")
    field = page.field("B").get("data-rw-on-input")
    size = next(n for n in page.dom.find_all("fieldset")).get("data-rw-on-change")
    page.click("More")
    page.fire(field, {"value": "text"})
    page.fire(size, {"value": "l"})
    assert "a= b=text size=l" in page.text


def test_a_callback_of_the_parent_does_not_make_rows_look_alike():
    app, picked = App(), []

    class Choices(Component):
        names: list
        on_pick: object

        def render(self):
            return Column(Button(n, on_click=partial(self.on_pick, n)) for n in self.names)

    @app.page("/")
    class Home(Page):
        names = State(factory=lambda: ["a", "b"])

        def pick(self, name):
            picked.append(name)
            self.names = ["c", "d"]

        def render(self):
            return Choices(names=self.names, on_pick=self.pick)

    page = TestClient(app).open("/")
    first = click_id(page, "a")
    page.fire(first, {})
    assert "error" in page.fire(first, {}, check=False)
    assert picked == ["a"]


def test_methods_with_the_same_decorator_are_not_taken_for_each_other():
    def noted(fn):
        def wrapper(self):
            fn(self)

        return wrapper

    class Orders:
        @noted
        def save(self): ...

        @noted
        def delete(self): ...

    assert len(set(ids_of(Orders().save, Orders().delete))) == 2


# -- the names themselves ---------------------------------------------------------------------------------------


def ids_of(*calls, key="k", scope=""):
    handlers, numbers = Handlers(), Counter()
    handlers.use_key(key)
    return [handlers.add(Handler(None, call, "click"), "c1", scope, numbers) for call in calls]


def test_an_id_does_not_change_when_the_code_around_the_function_moves():
    source = "def make(row):\n    return [lambda: print(row), lambda: print('other', row)]\ndef plain(): pass\n"
    before, after = {"__name__": "shop"}, {"__name__": "shop"}
    exec(source, before)
    exec("import os\n\n\n" + source.replace("pass", "return os"), after)
    ids = ids_of(*before["make"]("a"), before["plain"])
    assert ids == ids_of(*after["make"]("a"), after["plain"])
    assert len({hid.partition("~")[0] for hid in ids}) == 3  # the two lambdas are not taken for each other


def test_an_id_keeps_what_was_captured_to_itself():
    plain, other = ids_of(lambda answer="42": None), ids_of(lambda answer="42": None, key="another page view")
    assert plain != other and "42" not in plain[0]


def test_reading_what_was_captured_runs_no_code_of_it():
    class Row:
        def __getattr__(self, name):
            raise AssertionError(f"read {name}")

        def __eq__(self, other):
            raise AssertionError("compared")

        __hash__ = None

        def __repr__(self):
            raise AssertionError("shown")

        @property
        def id(self):
            raise AssertionError("a query")

    row = Row()
    ids_of(lambda row=row: None, partial(print, row), lambda: row, partial(print, [row], {"row": row}, x=row))


def test_a_handler_that_holds_itself_or_a_lot_is_named_too():
    holds_itself = []
    holds_itself.append(lambda: holds_itself)
    unset = (
        types.FunctionType((lambda: later).__code__, {}, closure=(types.CellType(),)) if (later := 1) is None else print
    )
    huge = [{"id": i, "text": "x" * 50} for i in range(100_000)]
    assert len(set(ids_of(holds_itself[0], unset, lambda huge=huge: huge, print, str, holds_itself.append))) == 6


# -- the warning of --dev -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("make", "button", "warned"),
    [
        (Opaque, by_default, True),
        (str, lambda page, row, i: Button("Delete", on_click=lambda i=i: page.delete(page.rows_[i])), True),
        (str, by_default, False),
        (lambda n: Item(n, n), by_default, False),
        (Opaque, lambda page, row, i: h("b", by_default(page, row, i), key=row.title), False),
    ],
    ids=["object without id", "index", "text", "object with id", "key"],
)
def test_dev_names_a_list_whose_rows_only_differ_in_their_order(make, button, warned, caplog, monkeypatch):
    monkeypatch.setattr("rational.runtime._warned_rows", set())
    page, _ = open_rows([make(name) for name in NAMES], button, debug=True)
    with caplog.at_level(logging.WARNING, "rational"):
        page.click("Redraw")
        assert "told apart" not in caplog.text  # nothing moved
        page.fire(row_button(page, 0), {})
        page.fire(row_button(page, 0), {})
    lines = [r.getMessage() for r in caplog.records if "told apart" in r.getMessage()]
    assert len(lines) == int(warned)  # once, not on every change
    assert not warned or ("Home: the on_click handlers" in lines[0] and "key=" in lines[0])
