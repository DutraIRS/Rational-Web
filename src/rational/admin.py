"""``Admin``: pages to browse, search, add, edit and delete database rows, generated from SQLAlchemy models.

::

    from rational import role
    from rational.admin import Admin

    admin = Admin(app, db, auth=role("admin"))
    admin.register(Note)
    admin.register(User, columns=["id", "name", "email"], readonly=["created"])

Each model gets a list (sortable, paged, searchable, with rows to select and delete), a form to add a row and
a form to edit or delete one, all under ``/admin``. Every page and every event checks ``auth``, which is
required: an admin panel is never public by accident. See :doc:`/batteries/admin`.
"""

from __future__ import annotations

import datetime
import decimal
import enum
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import quote

from pydantic import BaseModel, BeforeValidator, Field, create_model

from .component import Page
from .components import (
    Badge,
    ButtonLink,
    Column,
    Container,
    DataGrid,
    GridColumn,
    Heading,
    Input,
    Link,
    Main,
    Row,
    Text,
    grid_view,
)
from .components import Button as ButtonNode
from .components.modelform import ModelForm
from .errors import NotFound
from .events import js
from .messages import render_text
from .rendering.builder import h
from .state import State
from .styling.style import Style

if TYPE_CHECKING:
    from .access import Auth
    from .app import App
    from .backend.database import Database, Repository
    from .components.datagrid import GridView

log = logging.getLogger("rational")

# Column names hidden unless a register() argument names them: what an admin should not see or overwrite.
SENSITIVE = re.compile(r"password|passwd|secret|token|hash|salt|api_?key|private", re.IGNORECASE)
EDITABLE = (str, int, float, bool, decimal.Decimal, datetime.date, datetime.datetime, datetime.time)
SORTABLE = (str, int, float, decimal.Decimal, datetime.date, datetime.datetime, datetime.time)


def _blank_is_none(value: Any) -> Any:
    """An empty form field of a nullable column means ``NULL``, not an empty string or an invalid number."""
    return None if value == "" else value


def _python_type(column: Any) -> Any:
    """The Python type a column holds, if a form can edit it; ``None`` for JSON, binary and other types."""
    try:
        kind = column.type.python_type
    except NotImplementedError:
        return None
    if isinstance(kind, type) and issubclass(kind, enum.Enum):
        return kind
    return kind if kind in EDITABLE else None


def _label(column: Any) -> str:
    info = getattr(column, "info", {}) or {}
    return str(info.get("label") or column.key.replace("_", " ").strip().capitalize())


@dataclass
class _Field:
    name: str
    column: Any
    kind: Any  # the Python type, or None if a form cannot edit it
    label: str

    @property
    def generated(self) -> bool:
        """Filled in by the database: an auto-increment primary key."""
        return bool(self.column.primary_key and self.column.autoincrement in (True, "auto") and self.kind is int)

    def pydantic(self) -> tuple[Any, Any]:
        """The field's annotation and default for the form's Pydantic model."""
        column, kind = self.column, self.kind
        has_default = column.default is not None or column.server_default is not None
        extra: dict[str, Any] = {}
        length = getattr(column.type, "length", None)
        if kind is str and length:
            extra["max_length"] = length
        if kind is str and type(column.type).__name__ in ("Text", "UnicodeText"):
            extra["json_schema_extra"] = {"widget": "textarea"}
        if kind is bool:
            return kind, Field(default=False, title=self.label)
        if column.nullable or has_default:  # left empty: NULL, or the database's default
            return Annotated[kind | None, BeforeValidator(_blank_is_none)], Field(
                default=None, title=self.label, **extra
            )
        return kind, Field(title=self.label, **extra)


def _plain(value: Any) -> Any:
    """A column value as JSON data for the list's state: dates as ISO text, enums as their value."""
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return str(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


class ModelAdmin:
    """What the admin shows of one model: built by :meth:`Admin.register`."""

    def __init__(
        self,
        admin: Admin,
        model: type,
        *,
        columns: Sequence[str] | None,
        fields: Sequence[str] | None,
        readonly: Sequence[str],
        search: Sequence[str] | None,
        label: str | None,
    ) -> None:
        from sqlalchemy import inspect as sa_inspect

        from .backend.database import Repository

        mapper: Any = sa_inspect(model)
        if len(mapper.primary_key) != 1:
            raise TypeError(f"{model.__name__}: the admin needs a model with a primary key of one column")
        self.admin = admin
        self.model = model
        self.slug = str(getattr(model, "__tablename__", model.__name__)).lower().replace("_", "-")
        self.label = label or model.__name__
        self.repo: Repository[Any] = Repository(admin.db, model)
        every = {attr.key: _Field(attr.key, attr.columns[0], _python_type(attr.columns[0]), _label(attr.columns[0]))
                 for attr in mapper.column_attrs}  # fmt: skip
        self.pk = next(f for f in every.values() if f.column.primary_key)
        named = set(columns or ()) | set(fields or ()) | set(readonly) | set(search or ())
        if unknown := named - set(every):
            raise ValueError(f"{model.__name__} has no column {', '.join(sorted(unknown))}")
        visible = [f for f in every.values() if f.name in named or not SENSITIVE.search(f.name)]
        self.columns = [every[n] for n in columns] if columns is not None else visible
        if self.pk not in self.columns:
            self.columns.insert(0, self.pk)
        editable = [f for f in visible if f.kind is not None and not f.generated and f.name not in readonly]
        self.fields = [every[n] for n in fields] if fields is not None else editable
        if bad := [f.name for f in self.fields if f.kind is None]:
            raise ValueError(f"{model.__name__}: a form cannot edit {', '.join(bad)} (not text, a number or a date)")
        self.readonly = [f for f in visible if f not in self.fields]  # shown on the edit page as text
        self.search = [every[n] for n in search] if search is not None else [f for f in visible if f.kind is str]
        self.create_form = self._form("Create", self.fields)
        self.edit_form = self._form("Edit", [f for f in self.fields if f is not self.pk])  # the key stays

    def _form(self, kind: str, fields: list[_Field]) -> type[BaseModel]:
        spec: dict[str, Any] = {f.name: f.pydantic() for f in fields}
        return create_model(f"{self.model.__name__}{kind}Form", **spec)

    # -- URLs and values ----------------------------------------------------------------------------

    @property
    def url(self) -> str:
        """The list's path."""
        return f"{self.admin.path}/{self.slug}"

    def row_url(self, key: Any) -> str:
        """The edit page of the row with this primary key."""
        return f"{self.url}/{quote(str(key), safe='')}"

    def key_of(self, text: str) -> Any:
        """A primary key from the URL, as the column's Python type (a number, a UUID, a date...). Raises
        ``NotFound`` for text the key cannot be."""
        try:
            kind = self.pk.column.type.python_type
        except NotImplementedError:
            return text
        try:
            if kind in (datetime.date, datetime.datetime, datetime.time):
                return kind.fromisoformat(text)
            return kind(text)
        except (TypeError, ValueError):
            raise NotFound from None

    def grid_columns(self) -> list[GridColumn]:
        """The list's columns: the key links to the row's page, a boolean is a checkbox that cannot change."""
        out = []
        for f in self.columns:
            render: Any = None
            if f is self.pk:
                render = lambda row, f=f: Link(str(row[f.name]), href=self.row_url(row[f.name]))  # noqa: E731
            elif f.kind is bool:  # a checkbox that cannot be changed here, named for screen readers
                render = lambda row, f=f: h(  # noqa: E731
                    "input", type="checkbox", checked=bool(row[f.name]), disabled=True, aria_label=f.label
                )
            numeric = f.kind in (int, float, decimal.Decimal) and f is not self.pk
            out.append(
                GridColumn(
                    f.name, f.label, sortable=f.kind in SORTABLE, render=render, align="right" if numeric else "left"
                )
            )
        return out

    async def fetch(self, query: str, view: GridView) -> tuple[list[dict[str, Any]], int, int]:
        """One page of the list as JSON rows, the rows found, and the page shown: the last one if ``view`` asks
        for a page past the end (rows were deleted meanwhile)."""
        where, order = self.where(query), view.order_by(self.model)
        paged = await self.repo.page(*where, page=view.page, size=view.page_size, order_by=order)
        if not paged.items and view.page > 1:
            paged = await self.repo.page(*where, page=paged.pages, size=view.page_size, order_by=order)
        rows = [{f.name: _plain(getattr(r, f.name)) for f in self.columns} for r in paged.items]
        return rows, paged.total, paged.page

    def where(self, query: str) -> list[Any]:
        """The search: rows where one of the search columns contains ``query``, ignoring case."""
        from sqlalchemy import func, or_

        query = query.strip()
        if not query or not self.search:
            return []
        needle = query.lower()
        columns = [getattr(self.model, f.name) for f in self.search]
        return [or_(*(func.lower(c).contains(needle, autoescape=True) for c in columns))]

    async def delete(self, keys: Sequence[Any], user: Any) -> int:
        """Delete the rows with these keys, logging each one; how many there were to delete."""
        gone = 0
        for key in keys:
            if await self.repo.delete(self.key_of(str(key))):  # as the column's type: a UUID, say
                self.admin.record("admin.deleted", self, key, user)
                gone += 1
        return gone

    def values(self, row: Any) -> dict[str, Any]:
        """The row's values for the form, as JSON data: dates as ISO text, enums as their value."""
        return {f.name: _plain(getattr(row, f.name)) for f in self.fields}

    def to_save(self, data: BaseModel) -> dict[str, Any]:
        """The submitted values to write; an empty optional field of a column with a default is left out."""
        out = {}
        for name, value in data.model_dump().items():
            column = self.admin_field(name).column
            if value is None and not column.nullable:
                continue  # the database's default on insert, the current value on update
            out[name] = value
        return out

    def admin_field(self, name: str) -> _Field:
        """The field called ``name``."""
        return next(f for f in self.fields if f.name == name)


class Admin:
    """Admin pages for SQLAlchemy models, under ``path``.

    ``db`` is the database the models live in (default: ``App(database=...)``). ``auth`` is who may use
    them: ``role("admin")``, ``permission("admin")``, or ``"required"`` (anyone signed in). It is checked on
    every page and every event, like ``@app.page(auth=...)``. ``title`` names the panel (default: "Admin", in
    the visitor's language), and ``page_size`` is the rows per list page.

    Raises ``ValueError`` without ``auth``, or without a database.
    """

    def __init__(
        self,
        app: App,
        db: Database | None = None,
        *,
        auth: Auth,
        path: str = "/admin",
        title: str | None = None,
        page_size: int = 25,
    ) -> None:
        if not auth:
            raise ValueError("an admin panel needs auth=: role('admin'), permission(...) or 'required'")
        database = db if db is not None else app.db
        if database is None:
            raise ValueError("an admin panel needs a database: App(database=...) or Admin(app, db)")
        self.app = app
        self.db = database
        self.auth = auth
        self.path = "/" + path.strip("/")
        self.title = title
        self.page_size = page_size
        self.models: dict[str, ModelAdmin] = {}
        app.page(self.path, auth=auth)(_index_page(self))

    def register(
        self,
        model: type,
        *,
        columns: Sequence[str] | None = None,
        fields: Sequence[str] | None = None,
        readonly: Sequence[str] = (),
        search: Sequence[str] | None = None,
        label: str | None = None,
    ) -> ModelAdmin:
        """Add pages for ``model``: a list at ``/admin/<table>``, ``/admin/<table>/new`` and one page per row.

        ``columns`` are the list's columns (default: every column), ``fields`` what the forms edit (default:
        every column a form can edit), ``readonly`` columns shown on a row's page but not editable, and
        ``search`` the text columns the search looks in (default: all of them). Columns whose name says
        password, secret, token, hash, salt, private or api key are left out unless one of these names them.

        Raises ``TypeError`` for a model without a single-column primary key, and ``ValueError`` for a name
        that is not a column, or a field a form cannot edit.
        """
        spec = ModelAdmin(self, model, columns=columns, fields=fields, readonly=readonly, search=search, label=label)
        if spec.slug in self.models:
            raise ValueError(f"{model.__name__}: the admin already has pages at {spec.url}")
        self.models[spec.slug] = spec
        self.app.page(f"{spec.url}/new", auth=self.auth)(_new_page(spec))  # before {pk}, which would match "new"
        self.app.page(spec.url, auth=self.auth)(_list_page(spec))
        self.app.page(f"{spec.url}/{{pk:path}}", auth=self.auth)(_edit_page(spec))  # a key may hold a /
        return spec

    def heading(self) -> str:
        """The panel's name."""
        return self.title or render_text("rw.admin.title")

    def frame(self, title: str, *content: Any) -> Any:
        """A page of the panel: links to every model, the page's heading, its content, kept off the window's edges."""
        nav = Row(
            Link(self.heading(), href=self.path),
            *[Link(m.label, href=m.url) for m in self.models.values()],
            gap="1rem",
            wrap=True,
            tag="nav",
            aria_label=self.heading(),
        )
        body = Column(nav, Main(Heading(title, level=1), *content))
        return Container(body, max_width=1280, style=Style(padding_x="lg", padding_y="lg"))

    def title_of(self, page: str) -> str:
        """A page's ``<title>``: what it shows, then the panel's name."""
        heading = self.heading()
        return heading if page == heading else f"{page} - {heading}"

    def record(self, event: str, spec: ModelAdmin, key: Any, user: Any) -> None:
        """Log a change: what, which row, and who made it."""
        self.app.logging.record(event, model=spec.model.__name__, key=str(key), user=str(user))


class _AdminPage(Page):
    noindex = True  # never in a sitemap or a search engine


def _index_page(admin: Admin) -> type[Page]:
    class AdminIndex(_AdminPage):
        counts = State[dict[str, int]](factory=dict)

        async def mount(self) -> None:
            self.title = admin.title_of(admin.heading())
            self.counts = {slug: await m.repo.count() for slug, m in admin.models.items()}

        def render(self) -> Any:
            items = [
                Row(Link(m.label, href=m.url), Badge(render_text("rw.admin.rows", count=self.counts.get(slug, 0))))
                for slug, m in admin.models.items()
            ]
            return admin.frame(admin.heading(), *items)

    AdminIndex.__qualname__ = "Admin.Index"
    return AdminIndex


def _search_box(spec: ModelAdmin, query: str, on_input: Any) -> list[Any]:
    """The list's search field, if the model has text columns to look in."""
    if not spec.search:
        return []
    return [Input(render_text("rw.admin.search"), value=query, type="search", on_input=on_input)]


def _notices(saved: bool, failed: bool) -> list[Any]:
    """What became of the last save, for screen readers too."""
    out = [Text(render_text("rw.admin.saved"), role="status")] if saved else []
    return out + ([Text(render_text("rw.admin.not_saved"), role="alert")] if failed else [])


def _list_page(spec: ModelAdmin) -> type[Page]:
    admin = spec.admin
    columns = spec.grid_columns()

    class AdminList(_AdminPage):
        query = State("", query="q")
        page = State(1, query="page")
        sort = State("", query="sort")
        rows = State[list[dict[str, Any]]](factory=list)
        total = State(0)
        selected = State[list[Any]](factory=list)
        deleted = State(0)

        async def mount(self) -> None:
            self.title = admin.title_of(spec.label)
            await self.load()

        async def load(self) -> None:
            view = grid_view(columns, page=self.page, page_size=admin.page_size, sort=self.sort or None)
            self.rows, self.total, self.page = await spec.fetch(self.query, view)

        async def search(self, query: str) -> None:
            self.query, self.page = query, 1
            await self.load()

        async def sort_by(self, sort: str) -> None:
            self.sort, self.page = sort, 1
            await self.load()

        async def go_to(self, page: int) -> None:
            self.page = page
            await self.load()

        def select(self, keys: set[Any]) -> None:
            self.selected = sorted(keys, key=str)

        async def delete_selected(self) -> None:
            self.deleted = await spec.delete(self.selected, self.context.user)
            self.selected = []
            await self.load()

        def render(self) -> Any:
            view = grid_view(columns, page=self.page, page_size=admin.page_size, sort=self.sort or None)
            tools = Row(
                ButtonLink(render_text("rw.admin.add"), href=f"{spec.url}/new"),
                *_search_box(spec, self.query, self.search),
                ButtonNode(
                    render_text("rw.admin.delete_selected"),
                    variant="danger",
                    disabled=not self.selected,
                    on_click=[js.confirm(render_text("rw.admin.confirm_delete")), self.delete_selected],
                ),
                wrap=True,
                align="end",
            )
            notice = [Text(render_text("rw.admin.deleted", count=self.deleted), role="status")] if self.deleted else []
            grid = DataGrid(
                columns,
                self.rows,
                caption=spec.label,
                total=self.total,
                page=view.page,
                page_size=view.page_size,
                sort=view.sort_text,
                on_sort=self.sort_by,
                on_page=self.go_to,
                row_key=spec.pk.name,
                selected=self.selected,
                on_select=self.select,
                empty=render_text("rw.admin.empty"),
            )
            return admin.frame(spec.label, tools, *notice, grid)

    AdminList.__qualname__ = f"Admin.List[{spec.slug}]"
    return AdminList


def _new_page(spec: ModelAdmin) -> type[Page]:
    admin = spec.admin

    class AdminNew(_AdminPage):
        failed = State(False)

        def mount(self) -> None:
            self.title = admin.title_of(render_text("rw.admin.new", name=spec.label))

        async def create(self, data: BaseModel) -> None:
            from sqlalchemy.exc import SQLAlchemyError

            try:
                row = await spec.repo.add(**spec.to_save(data))
            except SQLAlchemyError:
                log.warning("the admin could not add a %s", spec.model.__name__, exc_info=True)
                self.failed = True
                return
            key = getattr(row, spec.pk.name)
            admin.record("admin.added", spec, key, self.context.user)
            self.navigate(spec.row_url(key))

        def render(self) -> Any:
            refused = [Text(render_text("rw.admin.not_saved"), role="alert")] if self.failed else []
            form = ModelForm(spec.create_form, on_submit=self.create, submit_label=render_text("rw.admin.save"))
            back = Link(render_text("rw.admin.back"), href=spec.url)
            return admin.frame(render_text("rw.admin.new", name=spec.label), *refused, form, back)

    AdminNew.create.__annotations__["data"] = spec.create_form  # the submitted form, validated against the model
    AdminNew.__qualname__ = f"Admin.New[{spec.slug}]"
    return AdminNew


def _edit_page(spec: ModelAdmin) -> type[Page]:
    admin = spec.admin

    class AdminEdit(_AdminPage):
        pk: str = ""
        values = State[dict[str, Any]](factory=dict)
        shown = State[dict[str, Any]](factory=dict)
        saved = State(False)
        failed = State(False)

        async def mount(self) -> None:
            row = await spec.repo.get(spec.key_of(self.pk))
            if row is None:
                raise NotFound
            self.title = admin.title_of(f"{spec.label} {self.pk}")
            self.values = spec.values(row)
            self.shown = {f.label: _plain(getattr(row, f.name)) for f in spec.readonly}

        async def save(self, data: BaseModel) -> None:
            from sqlalchemy.exc import SQLAlchemyError

            key = spec.key_of(self.pk)
            values = spec.to_save(data)
            try:
                row = await spec.repo.update(key, **values)
            except SQLAlchemyError:
                log.warning("the admin could not save %s %s", spec.model.__name__, key, exc_info=True)
                self.saved, self.failed = False, True
                return
            if row is None:  # deleted meanwhile
                raise NotFound
            admin.record("admin.saved", spec, key, self.context.user)
            self.values = spec.values(row)
            self.saved, self.failed = True, False

        async def remove(self) -> None:
            await spec.delete([spec.key_of(self.pk)], self.context.user)
            self.navigate(spec.url)

        def render(self) -> Any:
            facts = [Text(Text(name, tag="strong"), " ", "" if v is None else str(v)) for name, v in self.shown.items()]
            notes = _notices(self.saved, self.failed)
            form = ModelForm(
                spec.edit_form, values=self.values, on_submit=self.save, submit_label=render_text("rw.admin.save")
            )
            delete = ButtonNode(
                render_text("rw.admin.delete"),
                variant="danger",
                on_click=[js.confirm(render_text("rw.admin.confirm_delete")), self.remove],
            )
            back = Link(render_text("rw.admin.back"), href=spec.url)
            return admin.frame(f"{spec.label} {self.pk}", *facts, *notes, form, Row(delete, back))

    AdminEdit.save.__annotations__["data"] = spec.edit_form
    AdminEdit.__qualname__ = f"Admin.Edit[{spec.slug}]"
    return AdminEdit
