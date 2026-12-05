"""DataGrid: markup, paging, sorting and selection driven from the server, and what it does with hostile input."""

import asyncio
from dataclasses import dataclass

import pytest

from rational import (
    App,
    Badge,
    DataGrid,
    GridColumn,
    Page,
    State,
    Text,
    grid_view,
)
from rational.testing import TestClient

COLUMNS = [
    GridColumn("name", "Name", sortable=True),
    GridColumn("age", "Age", sortable=True, align="right"),
    GridColumn("secret", "Secret"),  # shown, but not a column to sort by
]
PLAIN = [GridColumn("name", "Name"), GridColumn("secret", "Secret")]
PEOPLE = [{"id": i, "name": f"person{i:02}", "age": 20 + i % 7, "secret": f"s{i}"} for i in range(1, 48)]


def open_page(page_cls, url="/"):
    app = App()
    app.page("/")(page_cls)
    return TestClient(app).open(url)


class People(Page):
    """A grid backed by a list, loading pages the way a handler would from a database."""

    page = State(1, query="page")
    sort = State("", query="sort")
    size = State(10, query="size")
    selected = State(factory=set)
    calls = State(factory=list)

    def sort_by(self, new: str):
        self.calls = [*self.calls, f"sort:{new}"]
        self.sort, self.page = new, 1

    def go_to(self, number: int):
        self.calls = [*self.calls, f"page:{number}"]
        self.page = number

    def choose(self, keys: set):
        self.calls = [*self.calls, f"select:{sorted(keys)}"]
        self.selected = keys

    def render(self):
        view = grid_view(COLUMNS, page=self.page, page_size=self.size, sort=self.sort, default_sort="name")
        rows = sorted(PEOPLE, key=lambda r: r[view.sort or "id"], reverse=view.descending)
        rows = rows[view.offset : view.offset + view.page_size]
        return [
            DataGrid(
                COLUMNS,
                rows,
                caption="People",
                total=len(PEOPLE),
                page=view.page,
                page_size=view.page_size,
                sort=view.sort_text,
                on_sort=self.sort_by,
                on_page=self.go_to,
                selected=self.selected,
                on_select=self.choose,
            ),
            Text("calls=" + ";".join(self.calls), id="calls"),
        ]


def names(view):
    return [td.text for td in view.dom.find_all("td") if td.text.startswith("person")]


def heading(view, text):
    (th,) = [th for th in view.dom.find_all("th") if text in th.text]
    return th


def calls(view):
    return view.dom.find_all(id="calls")[0].text.removeprefix("calls=")


def test_grid_is_a_captioned_table_with_headers_and_rows():
    view = open_page(People)
    assert view.dom.find_all("caption")[0].text == "People"
    assert [th.text for th in view.dom.find_all("th")][1:] == ["Name ▲", "Age ↕", "Secret"]
    assert all(th.attrs.get("scope") == "col" for th in view.dom.find_all("th"))
    assert names(view)[:2] == ["person01", "person02"] and len(names(view)) == 10
    region = view.dom.find_all(role="region")[0]
    assert region.attrs["aria-label"] == "People" and region.attrs["tabindex"] == "0"


def test_only_the_sorted_column_has_aria_sort_and_only_sortable_columns_have_buttons():
    view = open_page(People)
    assert heading(view, "Name").attrs["aria-sort"] == "ascending"  # the default sort
    assert "aria-sort" not in heading(view, "Age").attrs and "aria-sort" not in heading(view, "Secret").attrs
    assert [b.text for b in view.dom.find_all("th")[1].find_all("button")] == ["Name ▲"]
    assert heading(view, "Secret").find_all("button") == []


def test_clicking_a_header_flips_the_sort_and_the_page_restarts():
    view = open_page(People)
    view.click("Name")
    assert heading(view, "Name").attrs["aria-sort"] == "descending"
    assert names(view)[0] == "person47" and calls(view) == "sort:-name"
    view.click("Name")
    assert heading(view, "Name").attrs["aria-sort"] == "ascending" and calls(view) == "sort:-name;sort:name"
    view.click("Age")
    assert heading(view, "Age").attrs["aria-sort"] == "ascending" and "aria-sort" not in heading(view, "Name").attrs


def test_paging_summary_buttons_and_the_last_page():
    view = open_page(People)
    assert "Rows 1 to 10 of 47, page 1 of 5" in view.text
    nav = view.dom.find_all("nav")[0]
    assert nav.attrs["aria-label"] == "People, pages"
    assert nav.find_all("p")[0].attrs["aria-live"] == "polite"
    previous = next(b for b in nav.find_all("button") if b.text == "Previous")
    assert previous.attrs["aria-disabled"] == "true" and "data-rw-on-click" not in previous.attrs
    view.click("Next")
    assert "Rows 11 to 20 of 47, page 2 of 5" in view.text and calls(view) == "page:2"
    for _ in range(3):
        view.click("Next")
    assert "Rows 41 to 47 of 47, page 5 of 5" in view.text and len(names(view)) == 7
    nxt = next(b for b in view.dom.find_all("nav")[0].find_all("button") if b.text == "Next")
    assert nxt.attrs["aria-disabled"] == "true" and "data-rw-on-click" not in nxt.attrs
    view.click("Previous")
    assert "page 4 of 5" in view.text


def test_a_single_page_has_no_buttons():
    class Small(Page):
        def render(self):
            return DataGrid(COLUMNS[:1], PEOPLE[:3], caption="Few", on_sort=lambda s: None)

    view = open_page(Small)
    assert "Rows 1 to 3 of 3, page 1 of 1" in view.text and view.dom.find_all("nav")[0].find_all("button") == []


def test_empty_grid_says_so_and_loading_marks_it_busy():
    class Empty(Page):
        def render(self):
            return [
                DataGrid(PLAIN, [], caption="Nothing", empty="No people yet"),
                DataGrid(PLAIN, [], caption="Wait", loading=True),
                DataGrid(PLAIN, PEOPLE[:2], caption="Refresh", loading=True),
            ]

    view = open_page(Empty)
    assert "No people yet" in view.text and "No rows" in view.text
    tables = view.dom.find_all("table")
    assert [t.attrs.get("aria-busy") for t in tables] == [None, "true", "true"]
    assert "Loading…" in tables[1].text
    assert "Loading…" in view.dom.find_all("nav")[1].text
    assert "person02" in tables[2].text  # old rows stay while the new page loads


def test_selection_toggles_rows_keeps_other_pages_and_selects_the_page():
    view = open_page(People)
    boxes = view.dom.find_all("input", type="checkbox")
    assert len(boxes) == 11 and boxes[0].attrs["aria-label"] == "Select all rows on this page"
    assert boxes[1].attrs["aria-label"] == "Select person01"
    view.fire(boxes[2].attrs["data-rw-on-change"], {"value": True})
    assert calls(view) == "select:[2]"
    view.click("Next")
    view.fire(view.dom.find_all("input", type="checkbox")[1].attrs["data-rw-on-change"], {"value": True})
    assert calls(view).endswith("select:[2, 11]")
    view.fire(view.dom.find_all("input", type="checkbox")[0].attrs["data-rw-on-change"], {"value": True})
    assert len(view.dom.find_all("input", type="checkbox", checked="")) == 11  # every row and the header
    view.fire(view.dom.find_all("input", type="checkbox")[0].attrs["data-rw-on-change"], {"value": False})
    assert calls(view).endswith("select:[2]")  # only this page's rows leave the selection
    view.fire(view.dom.find_all("input", type="checkbox")[3].attrs["data-rw-on-change"], {"value": "yes please"})
    assert "error" not in view.last or view.last["error"]["code"] == "validation_error"


def test_selected_rows_are_marked_by_a_checked_box_and_a_highlight():
    class Picked(Page):
        def render(self):
            return DataGrid(PLAIN, PEOPLE[:3], caption="P", selected={2}, on_select=lambda s: None)

    view = open_page(Picked)
    boxes = view.dom.find_all("input", type="checkbox")
    assert ["checked" in b.attrs for b in boxes] == [False, False, True, False]
    rows = view.dom.find_all("tr")[1:]
    assert rows[1].attrs["class"] != rows[0].attrs["class"]


def test_cells_can_be_rendered_and_values_become_text():
    @dataclass
    class Item:
        id: int
        name: str
        ok: bool
        note: str | None = None

    class Items(Page):
        def render(self):
            cols = [
                GridColumn("name", "Name"),
                GridColumn("ok", "OK"),
                GridColumn("note", "Note"),
                GridColumn("id", "Tag", render=lambda row: Badge(f"#{row.id}")),
            ]
            return DataGrid(cols, [Item(1, "<b>x</b>", False)], caption="Items")

    view = open_page(Items)
    assert "&lt;b&gt;x&lt;/b&gt;" in view.html and "<b>x</b>" not in view.html
    assert "False" in view.text and "#1" in view.text


def test_a_callable_row_key():
    class Keyed(Page):
        def render(self):
            return DataGrid(PLAIN[:1], [{"name": "a"}, {"name": "b"}], caption="K", row_key=lambda r: r["name"])

    assert 'data-rw-key="row-b"' in open_page(Keyed).html


@pytest.mark.parametrize(
    ("build", "message"),
    [
        (lambda: DataGrid([], [], caption="x"), "at least one column"),
        (lambda: DataGrid(COLUMNS, [], caption="x"), "needs on_sort"),
        (lambda: DataGrid(PLAIN, PEOPLE[:2], caption="x", total=99), "needs on_page"),
        (lambda: DataGrid(PLAIN, PEOPLE[:5], caption="x", page_size=3), "one page at a time"),
        (lambda: DataGrid(PLAIN, [{"id": i} for i in range(101)], caption="x", page_size=500), "one page at a time"),
        (lambda: DataGrid(PLAIN, [PEOPLE[0], PEOPLE[0]], caption="x"), "unique key"),
        (lambda: GridColumn("1bad", "x"), "identifier"),
        (lambda: GridColumn("-name", "x"), "identifier"),
        (lambda: GridColumn("a b", "x"), "identifier"),
        (lambda: GridColumn("a", "x", align="middle"), "alignment"),
    ],
)
def test_misuse_fails_early(build, message):
    with pytest.raises(ValueError, match=message):
        build()


# -- what the browser sends is not trusted ------------------------------------------------------


@pytest.mark.parametrize(
    ("page", "page_size", "sort", "expected"),
    [
        (3, 20, "name", (3, 20, "name", False)),
        ("3", "20", "-age", (3, 20, "age", True)),
        (0, 20, None, (1, 20, None, False)),
        (-7, 0, "", (1, 1, None, False)),
        ("abc", "abc", 5, (1, 20, None, False)),
        (None, None, None, (1, 20, None, False)),
        (True, True, True, (1, 20, None, False)),
        (10**30, 10**30, "name", (1, 20, "name", False)),  # too many digits to be a page or a size
        ("99999999999999999999", "100000", "secret", (1, 100, None, False)),
        ("1e9", "1.5", "name", (1, 20, "name", False)),
        (1, 101, "password", (1, 100, None, False)),
        (1, 5, "--name", (1, 5, None, False)),
        (1, 5, "name; DROP TABLE x", (1, 5, None, False)),
        (1, 5, "NAME", (1, 5, None, False)),
        (1, 5, " name", (1, 5, None, False)),
        (1, 5, "-", (1, 5, None, False)),
        (1, 5, ["name"], (1, 5, None, False)),
    ],
)
def test_grid_view_makes_untrusted_values_safe(page, page_size, sort, expected):
    view = grid_view(COLUMNS, page=page, page_size=page_size, sort=sort)
    assert (view.page, view.page_size, view.sort, view.descending) == expected


def test_grid_view_uses_the_default_sort_only_when_the_sort_is_not_allowed():
    assert grid_view(COLUMNS, sort="secret", default_sort="-age").sort_text == "-age"
    assert grid_view(COLUMNS, sort="name", default_sort="-age").sort_text == "name"
    assert grid_view(COLUMNS, sort=None, default_sort="secret").sort_text is None  # the default must be allowed too
    assert grid_view(COLUMNS, page_size=500, max_page_size=50).page_size == 50
    assert grid_view(COLUMNS, page=3, page_size=20).offset == 40


@pytest.mark.parametrize(
    "url",
    [
        "/?sort=secret&page=-5&size=100000",
        "/?sort=-secret;drop&page=abc&size=0",
        "/?sort=__class__&page=99999999999999999999&size=-1",
        "/?sort=--name&page=1.5&size=1e9",
    ],
)
def test_a_forged_url_gives_a_valid_page(url):
    view = open_page(People, url)
    assert view.status_code == 200
    assert heading(view, "Name").attrs["aria-sort"] == "ascending"  # back to the default
    assert "aria-sort" not in heading(view, "Secret").attrs
    assert 1 <= len(names(view)) <= 100


def test_a_page_beyond_the_end_shows_no_rows_and_leads_back():
    view = open_page(People, "/?page=50")
    assert names(view) == [] and "No rows on page 50 of 5" in view.text
    view.click("Previous")
    assert calls(view) == "page:5" and len(names(view)) == 7  # to the last page, not to page 49


def test_a_forged_event_cannot_choose_the_sort_or_page():
    view = open_page(People)
    sort_handler = next(b for b in view.dom.find_all("button") if b.text.startswith("Age")).attrs["data-rw-on-click"]
    for forged in ({"value": "secret"}, {"sort": "secret"}, {"value": "-password"}, {}):
        view.fire(sort_handler, forged)
    assert set(calls(view).split(";")) == {"sort:age", "sort:-age"}  # the column the button is for, whatever was sent
    view.fire("c0.9999", {"value": "secret"}, check=False)  # a handler id the page never rendered
    assert view.last["error"]["code"] == "stale"
    assert "aria-sort" not in heading(view, "Secret").attrs


def test_selection_cannot_be_forged_into_the_handler():
    view = open_page(People)
    box = view.dom.find_all("input", type="checkbox")[1].attrs["data-rw-on-change"]
    for forged in ("1", 1, None, ["x"], {"a": 1}, "evil"):
        view.fire(box, {"value": forged}, check=False)
    # Only a real boolean (or what pydantic reads as one) can reach the handler, and then only as this row's key.
    assert all(call == "select:[1]" for call in calls(view).split(";") if call)


# -- with a database --------------------------------------------------------------------------


def test_view_orders_a_repository_page_with_a_stable_tie_break(tmp_path):
    sa = pytest.importorskip("sqlalchemy")
    pytest.importorskip("aiosqlite")
    from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

    from rational.backend.database import Database, Repository

    class Base(DeclarativeBase):
        pass

    class Person(Base):
        __tablename__ = "people"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        age: Mapped[int]

    columns = [GridColumn("name", "Name", sortable=True), GridColumn("age", "Age", sortable=True)]

    async def run():
        db = Database(f"sqlite+aiosqlite:///{(tmp_path / 'p.db').as_posix()}", metadata=Base.metadata)
        await db.create_all()
        people = Repository(db, Person)
        for i in range(25):
            await people.add(name=f"p{i:02}", age=30 + i % 3)  # many equal ages
        seen: list[int] = []
        for page in (1, 2, 3):
            view = grid_view(columns, page=page, page_size=10, sort="-age")
            paged = await people.page(page=view.page, size=view.page_size, order_by=view.order_by(Person))
            ages = [p.age for p in paged.items]
            assert ages == sorted(ages, reverse=True)
            seen += [p.id for p in paged.items]
        assert sorted(seen) == list(range(1, 26))  # every row exactly once across the pages
        unsorted = grid_view(columns, page=1, page_size=3)
        assert unsorted.order_by(Person) is None
        assert [p.id for p in (await people.page(size=3, order_by=unsorted.order_by(Person))).items] == [1, 2, 3]
        with pytest.raises(AttributeError):
            grid_view(columns, sort="name").order_by(object)
        await db.dispose()

    asyncio.run(run())
    assert sa is not None
