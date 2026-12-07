"""Diagrams drawn from an app's code: the ERD of its tables, the UML of its pages, components and services, as
Mermaid text and as SVG, from Python, the command line and the admin panel."""

import asyncio
import xml.etree.ElementTree as ET

import pytest
from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import NullPool

from rational import App, Page, State, role
from rational import Text as TextNode
from rational.admin import Admin
from rational.backend import Service, remote
from rational.backend.database import Database
from rational.cli import serve
from rational.component import Component
from rational.diagrams import erd, uml, write_diagrams
from rational.testing import TestClient

SECRET = "s" * 40


class Base(DeclarativeBase):
    pass


class Author(Base):
    __tablename__ = "authors"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(120), unique=True)
    mentor_id: Mapped[int | None] = mapped_column(ForeignKey("authors.id"))


class Book(Base):
    __tablename__ = "books"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(80))
    author_id: Mapped[int] = mapped_column(ForeignKey("authors.id"))
    editor_id: Mapped[int | None] = mapped_column(ForeignKey("authors.id"))


class Cover(Base):
    __tablename__ = "covers"
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), primary_key=True)
    colour: Mapped[str] = mapped_column(String(20))


class Library(Service):
    """Books, over HTTP."""

    @remote(method="GET")
    async def count(self) -> int:
        return 0

    @remote
    async def lend(self, book_id: int) -> None:
        return None


class Shelf(Component):
    label: str = "Shelf"
    books = State[list[str]](factory=list)
    open = State(False)

    def toggle(self) -> None:
        self.open = not self.open

    def render(self):
        return TextNode(self.label)


class FancyShelf(Shelf):
    def render(self):
        return TextNode("fancy")


class Home(Page):
    picked = State(0)

    def render(self):
        return Shelf(label="Home")

    async def lend(self, book_id: int) -> None:
        await self.remote(Library.lend, book_id)


class BookPage(Page):
    book_id: int = 0

    def render(self):
        return FancyShelf()


def make_app():
    app = App(secret_key=SECRET)
    app.page("/")(Home)
    app.page("/books/{book_id}")(BookPage)
    app.service(Library)
    return app


# -- ERD ------------------------------------------------------------------------------------------------


def test_the_erd_lists_each_table_with_its_keys_and_the_lines_between_them():
    diagram = erd(Base.metadata)
    assert [e.name for e in diagram.entities] == ["authors", "books", "covers"]
    authors = diagram.entities[0]
    assert ("PK", "id", "INTEGER") in authors.fields and ("UK", "email", "VARCHAR(120)") in authors.fields
    lines = {(r.source, r.target, r.kind, r.label) for r in diagram.relations}
    assert lines == {
        ("authors", "authors", "maybe-one", "mentor_id"),  # a table may point to itself
        ("books", "authors", "many-to-one", "author_id"),
        ("books", "authors", "maybe-one", "editor_id"),
        ("covers", "books", "one-to-one", "book_id"),
    }


def test_the_erd_as_mermaid():
    text = erd(Base.metadata, include=["books", "authors"]).mermaid()
    assert text.startswith("erDiagram\n")
    assert "    books {\n        INTEGER id PK\n        VARCHAR_80 title\n        INTEGER author_id FK\n" in text
    assert '    books }o--|| authors : "author_id"\n' in text
    assert '    books }o--o| authors : "editor_id"\n' in text
    assert "covers" not in text  # left out, and so is its line


def test_tables_are_chosen_by_name_patterns_without_case():
    assert [e.name for e in erd(Base, exclude=["COVER*"]).entities] == ["authors", "books"]
    assert [e.name for e in erd([Book], include=["b*"]).entities] == ["books"]
    assert not erd(Base, include=["nothing"])


def test_an_app_finds_the_tables_of_its_database_and_of_the_bases_it_imported(tmp_path):
    app = App(secret_key=SECRET, database=f"sqlite+aiosqlite:///{(tmp_path / 'd.db').as_posix()}")
    assert {"authors", "books", "covers"} <= {e.name for e in erd(app).entities}
    with pytest.raises(TypeError, match="cannot find database tables"):
        erd("books")


# -- UML ------------------------------------------------------------------------------------------------


def test_the_uml_shows_pages_with_routes_components_and_services_with_endpoints():
    diagram = uml(make_app())
    boxes = {e.name: e for e in diagram.entities}
    assert list(boxes) == ["Home", "BookPage", "FancyShelf", "Shelf", "Library"]
    assert boxes["Home"].stereotype == "page" and boxes["Home"].notes == ["/"]
    assert boxes["Home"].fields == [("-", "picked", "int")] and boxes["Home"].methods == ["lend(book_id: int) None"]
    assert boxes["BookPage"].notes == ["/books/{book_id}"] and boxes["BookPage"].fields == [("+", "book_id", "int")]
    shelf = boxes["Shelf"]
    assert shelf.stereotype == "component"
    assert shelf.fields == [("+", "label", "str"), ("-", "books", "list[str]"), ("-", "open", "bool")]
    assert shelf.methods == ["toggle() None"]  # render and the framework's methods are left out
    assert boxes["Library"].notes == ["GET /api/library/count", "POST /api/library/lend"]
    lines = {(r.source, r.target, r.kind) for r in diagram.relations}
    assert lines == {
        ("Home", "Shelf", "uses"),
        ("Home", "Library", "uses"),
        ("BookPage", "FancyShelf", "uses"),
        ("FancyShelf", "Shelf", "inherits"),
    }


def test_the_uml_is_filtered_by_kind_and_name():
    app = make_app()
    assert [e.name for e in uml(app, kinds={"services"}).entities] == ["Library"]
    assert [e.name for e in uml(app, kinds=["pages", "services"], exclude=["home"]).entities] == ["BookPage", "Library"]
    assert [e.name for e in uml(app, include=["*Shelf"]).entities] == ["FancyShelf", "Shelf"]
    with pytest.raises(ValueError, match="unknown diagram kind tables"):
        uml(app, kinds={"tables"})


def test_the_framework_s_own_pages_are_left_out_unless_asked_for():
    app = App(secret_key=SECRET, database="sqlite+aiosqlite://")
    Admin(app, auth=role("admin"))
    assert not uml(app)
    assert "AdminIndex" in {e.name for e in uml(app, framework=True).entities}


def test_the_uml_as_mermaid():
    text = uml(make_app()).mermaid()
    assert text.startswith("classDiagram\n")
    assert "    class Shelf {\n        <<component>>\n        +label: str\n        -books: list~str~\n" in text
    assert "        +/books/(book_id)\n" in text  # braces would end the class body
    assert "    Shelf <|-- FancyShelf\n" in text and "    Library <.. Home\n" in text


# -- SVG ------------------------------------------------------------------------------------------------


def test_the_svg_is_a_valid_document_with_every_box_and_line():
    svg = erd(Base.metadata).svg()
    root = ET.fromstring(svg)
    ns = "{http://www.w3.org/2000/svg}"
    assert root.tag == f"{ns}svg" and root.get("role") == "img"
    titles = [g.find(f"{ns}title").text for g in root.iter(f"{ns}g")]
    assert titles == ["authors", "books", "covers"]
    assert len([p for p in root.iter(f"{ns}path") if p.get("marker-end")]) == 4
    assert root.find(f"{ns}style") is not None  # a file on its own: light or dark with the system


def test_in_a_page_the_svg_takes_the_page_s_colours_and_needs_no_style_element():
    svg = uml(make_app()).svg(background=False)
    root = ET.fromstring(svg)
    assert root.find("{http://www.w3.org/2000/svg}style") is None  # a Content-Security-Policy may refuse one
    assert root.get("fill") == "currentColor" and "class=" not in svg


def test_names_are_escaped_in_the_svg():
    from rational.diagrams import Diagram, Entity

    svg = Diagram("uml", [Entity("A<b>&c", "page", notes=['/x?a="1"'])], []).svg()
    ET.fromstring(svg)  # still well formed
    assert "A&lt;b&gt;&amp;c" in svg and "<b>" not in svg


def test_a_box_in_the_way_is_gone_round():
    diagram = uml(make_app())
    svg = diagram.svg()
    # Home (top row) uses Library (bottom row) and the components sit between them: the line bends
    assert any(d.count("L") == 3 for d in _paths(svg))


def _paths(svg):
    root = ET.fromstring(svg)
    return [p.get("d") for p in root.iter("{http://www.w3.org/2000/svg}path") if p.get("marker-end")]


# -- files and the command line -------------------------------------------------------------------------


def test_write_diagrams_writes_mermaid_and_svg_for_both(tmp_path):
    app = make_app()
    app.db = Database("sqlite+aiosqlite://", metadata=Base.metadata)
    written = write_diagrams(app, tmp_path / "out", include=["authors", "books", "Home", "Shelf"])
    assert sorted(p.name for p in written) == ["erd.mmd", "erd.svg", "uml.mmd", "uml.svg"]
    assert (
        "authors" in (tmp_path / "out" / "erd.mmd").read_text()
        and "covers" not in (tmp_path / "out" / "erd.mmd").read_text()
    )
    ET.fromstring((tmp_path / "out" / "uml.svg").read_text(encoding="utf-8"))


def test_the_diagrams_flag_writes_them_instead_of_serving(tmp_path, capsys):
    app = make_app()
    with pytest.raises(SystemExit) as stop:
        serve(app, ["--diagrams", str(tmp_path), "--diagram-kinds", "pages,services", "--diagram-skip", "Book*"])
    assert stop.value.code == 0
    text = (tmp_path / "uml.mmd").read_text()
    assert "class Home" in text and "class Library" in text and "BookPage" not in text and "Shelf" not in text
    assert "wrote" in capsys.readouterr().out
    with pytest.raises(SystemExit) as stop:
        serve(app, ["--diagrams", str(tmp_path), "--diagram-kinds", "tables"])
    assert stop.value.code == 2 and "unknown diagram kind" in capsys.readouterr().err


# -- the admin panel ------------------------------------------------------------------------------------


def make_admin(tmp_path, **options):
    db = Database(f"sqlite+aiosqlite:///{(tmp_path / 'admin.db').as_posix()}", poolclass=NullPool)
    asyncio.run(db.create_all(Base))
    app = make_app()

    @app.authenticate
    def who(ctx):
        session = ctx.peek_session()
        return session.user if session is not None else None

    app.roles(lambda name: {"admin"} if name == "ada" else set())

    @app.page("/login")
    class Login(Page):
        def mount(self):
            self.context.session.login("ada")

        def render(self):
            return TextNode("signed in")

    admin = Admin(app, db, auth=role("admin"), **options)
    admin.register(Author)
    admin.register(Book)
    browser = TestClient(app)
    browser.open("/login")
    return app, admin, browser


def test_the_admin_shows_the_erd_and_hides_a_table_when_asked(tmp_path):
    _, _, browser = make_admin(tmp_path)
    page = browser.open("/admin/diagrams")
    (here,) = page.dom.find_all("a", **{"aria-current": "page"})
    assert here.get("href") == "/admin/diagrams"
    assert "<svg" in page.html and ">authors</title>" in page.html and ">covers</title>" in page.html
    assert "erDiagram" in page.text  # the Mermaid source, to copy
    (box,) = page.dom.find_all("input", name="table-covers")
    page.fire(box.attrs["data-rw-on-change"], {"value": False})
    assert ">covers</title>" not in page.html and ">books</title>" in page.html


def test_the_admin_shows_the_uml_filtered_by_kind_and_name(tmp_path):
    _, _, browser = make_admin(tmp_path)
    page = browser.open("/admin/diagrams")
    (classes,) = [b for b in page.dom.find_all("button") if b.text == "Classes"]
    page.fire(classes.attrs["data-rw-on-click"], {})
    assert ">Home</title>" in page.html and ">Library</title>" in page.html and "classDiagram" in page.text
    assert ">AdminIndex</title>" not in page.html  # the panel's own pages are not the app's design
    (pages,) = page.dom.find_all("input", name="kind-pages")
    page.fire(pages.attrs["data-rw-on-change"], {"value": False})
    assert ">Home</title>" not in page.html and ">Shelf</title>" in page.html
    (names,) = [i for i in page.dom.find_all("input") if i.get("placeholder") == "Poll*, Home"]
    page.fire(names.attrs["data-rw-on-input"], {"value": "lib*"})
    assert ">Library</title>" in page.html and ">Shelf</title>" not in page.html


def test_the_diagrams_page_can_be_left_out_and_keeps_its_address(tmp_path):
    _, admin, browser = make_admin(tmp_path, diagrams=False)
    assert "/admin/diagrams" not in {a.get("href") for a in browser.open("/admin").dom.find_all("a")}

    class Diagram(Base):
        __tablename__ = "diagrams"
        id: Mapped[int] = mapped_column(primary_key=True)

    admin.register(Diagram)  # the address is free
    (tmp_path / "other").mkdir()
    _, other, _ = make_admin(tmp_path / "other")
    with pytest.raises(ValueError, match="already has pages at /admin/diagrams"):
        other.register(Diagram)


def test_the_export_buttons_download_what_the_page_shows(tmp_path):
    _, _, browser = make_admin(tmp_path)
    page = browser.open("/admin/diagrams")
    (box,) = page.dom.find_all("input", name="table-covers")
    page.fire(box.attrs["data-rw-on-change"], {"value": False})
    links = {a.text: a for a in page.dom.find_all("a") if a.text.startswith("Export")}
    assert set(links) == {"Export SVG", "Export Mermaid"}
    svg_link = links["Export SVG"]
    assert svg_link.get("download") == "erd.svg" and svg_link.get("href") == "/admin/diagrams/erd.svg?hide=covers"
    svg = browser.http.get(svg_link.get("href"))
    assert svg.status_code == 200 and svg.headers["content-type"].startswith("image/svg+xml")
    assert svg.headers["content-disposition"] == 'attachment; filename="erd.svg"'
    assert svg.headers["cache-control"] == "no-store"
    assert ">books</title>" in svg.text and ">covers</title>" not in svg.text
    ET.fromstring(svg.text)
    mermaid = browser.http.get("/admin/diagrams/uml.mmd?kinds=services&names=")
    assert mermaid.status_code == 200 and mermaid.text.startswith("classDiagram") and "class Library" in mermaid.text
    assert "class Home" not in mermaid.text
    assert browser.http.get("/admin/diagrams/uml.mmd?kinds=tables").status_code == 400
    assert browser.http.get("/admin/diagrams/erd.png").status_code == 404


def test_only_those_the_panel_lets_in_can_export(tmp_path):
    app, _, _ = make_admin(tmp_path)
    stranger = TestClient(app)
    assert stranger.http.get("/admin/diagrams/erd.svg").status_code == 401
    assert stranger.http.get("/admin/diagrams/uml.mmd").status_code == 401
