"""``Admin``: pages to browse, search, add, edit and delete database rows, generated from SQLAlchemy models.

::

    from rational import role
    from rational.admin import Admin

    admin = Admin(app, db, auth=role("admin"))
    admin.register(Note)
    admin.register(User, columns=["id", "name", "email"], readonly=["created"])

Each model gets a list (sortable, paged, searchable, with rows to select and delete), a form to add a row and
a form to edit or delete one, all under ``/admin``. ``@admin.page("review")`` adds a page of your own.
Every page and every event checks ``auth``, which is required: an admin panel is never public by accident. See
:doc:`/batteries/admin`.
"""

from __future__ import annotations

import datetime
import decimal
import enum
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, NamedTuple, TypeVar
from urllib.parse import quote, urlencode

from pydantic import BaseModel, BeforeValidator, Field, create_model

from .access import needs
from .component import Page
from .components import Button as ButtonNode
from .components import (
    ButtonLink,
    Card,
    Checkbox,
    Column,
    Container,
    DataGrid,
    Grid,
    GridColumn,
    Heading,
    Input,
    Link,
    Main,
    Row,
    Text,
    grid_view,
)
from .components.modelform import ModelForm
from .concurrency import maybe_await
from .errors import NotFound
from .events import js
from .http import READS
from .messages import render_text
from .rendering.builder import h
from .rendering.nodes import unsafe_html
from .state import State
from .styling.style import Style

if TYPE_CHECKING:
    from .access import Auth
    from .app import App
    from .backend.database import Database, Repository
    from .components.datagrid import GridView

log = logging.getLogger("rational")

P = TypeVar("P", bound=type[Page])

# Column names hidden unless a register() argument names them: what an admin should not see or overwrite.
SENSITIVE = re.compile(
    r"password|passwd|secret|token|hash|salt|api_?key|private|recovery|otp|credential", re.IGNORECASE
)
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

    @property
    def ticked(self) -> bool:
        """Whether the form to add a row starts with this boolean ticked: the column's default, in Python or in
        the database. One that a function works out is not known before the row is added, and starts unticked."""
        default = self.column.default if self.column.default is not None else self.column.server_default
        return str(getattr(default, "arg", None)).strip("'").lower() in ("true", "t", "1")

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
            return kind, Field(default=self.ticked, title=self.label)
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
        actions: Mapping[str, Callable[[Any], Any]] | None = None,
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
        self.actions: dict[str, Callable[[Any], Any]] = {}
        for label, action in (actions or {}).items():
            if not isinstance(label, str) or not label.strip():
                raise ValueError(f"{model.__name__}: an action needs the label its button shows")
            if not callable(action):
                raise TypeError(f"{model.__name__}: the action {label!r} must be a callable that takes the row")
            self.actions[label] = action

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
            key = kind(text)
            if isinstance(key, int) and not -(2**63) <= key < 2**63:
                raise ValueError(text)  # no database column holds it, and some drivers fail on it
            return key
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

    async def delete(self, keys: Sequence[Any], user: Any) -> tuple[int, int]:
        """Delete the rows with these keys, logging each one: how many went, and how many the database kept
        (another table refers to them)."""
        from sqlalchemy.exc import SQLAlchemyError

        gone = kept = 0
        for key in keys:
            try:
                deleted = await self.repo.delete(self.key_of(str(key)))  # as the column's type: a UUID, say
            except SQLAlchemyError:
                log.warning("the admin could not delete %s %s", self.model.__name__, key, exc_info=True)
                kept += 1
                continue
            if deleted:
                self.admin.record("admin.deleted", self, key, user)
                gone += 1
        return gone, kept

    async def run(self, name: str, key: Any, user: Any) -> str | None:
        """Run the action ``name`` on the row with this key, under the panel's auth; its message, if it gave one."""
        action = self.actions.get(name)
        if action is None:
            raise ValueError(f"{name!r} is not an action of {self.model.__name__}")
        row = await self.repo.get(self.key_of(str(key)))
        if row is None:
            raise NotFound
        result = await maybe_await(action(row))
        self.admin.record("admin.action", self, key, user, action=name)
        return result if isinstance(result, str) else None

    async def run_all(self, name: str, keys: Sequence[Any], user: Any) -> int:
        """Run the action ``name`` for each key, skipping rows that are gone; how many it ran on."""
        done = 0
        for key in keys:
            try:
                await self.run(name, key, user)
            except NotFound:
                continue
            done += 1
        return done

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

    async def save(self, key: Any, data: BaseModel, shown: dict[str, Any]) -> Any | None:
        """Write the submitted values that differ from the ``shown`` ones; the row, or ``None`` if the database
        refused. Somebody else may have changed the others since the page opened: writing them would undo that.
        Raises ``NotFound`` if the row is gone."""
        from sqlalchemy.exc import SQLAlchemyError

        changed = {
            name: value
            for name, value in self.to_save(data).items()
            if _plain(value) != shown.get(name)
            and not (value is False and shown.get(name) is None)  # NULL shows as an unticked box, and still is one
        }
        try:
            row = await self.repo.update(key, **changed)
        except SQLAlchemyError:
            log.warning("the admin could not save %s %s", self.model.__name__, key, exc_info=True)
            return None
        if row is None:  # deleted meanwhile
            raise NotFound
        return row

    def admin_field(self, name: str) -> _Field:
        """The field called ``name``."""
        return next(f for f in self.fields if f.name == name)


# -- the look ------------------------------------------------------------------------------------------

_BAR = Style(background="surface", border_bottom=True, shadow="sm")
_BAR_ROW = Style(min_height=60, padding_y="sm")
_BRAND = Style(font_weight=700, font_size="lg", color="on_surface", text_decoration="none")
_TAB = Style(
    padding_x="md",
    padding_y="xs",
    border_radius="full",
    color="muted",
    font_weight=500,
    text_decoration="none",
    transition=True,
    hover=Style(background="surface_alt", color="on_surface"),
)
_TAB_HERE = _TAB | Style(background="surface_alt", color="primary", font_weight=600)
_PAGE = Style(padding_y="xl", layout="vertical", gap="lg")
_TITLE = Style(font_size="2xl", margin=0)
_PANEL = Style(max_width=720, width="100%")
_MODEL_CARD = Style(gap="sm")
_MODEL_NAME = Style(font_size="lg", margin=0)
_DRAWING = Style(overflow="auto", padding="md")
_SOURCE = Style(
    overflow="auto", max_height=480, padding="md", margin=0, font_family="mono", font_size="sm",
    background="surface_alt", border_radius="md", white_space="pre",
)  # fmt: skip
_DIAGRAMS = "diagrams"  # the Diagrams page's slug, under the panel's path
_SLUG = re.compile(r"[A-Za-z0-9_-]+")


class _OwnPage(NamedTuple):
    """A page that the app added to the panel with :meth:`Admin.page`."""

    label: str
    url: str
    summary: Callable[[], Any] | None


class _Tab(NamedTuple):
    slug: str
    label: str
    url: str


class Admin:
    """Admin pages for SQLAlchemy models, under ``path``.

    ``db`` is the database the models live in (default: ``App(database=...)``). ``auth`` is who may use
    them: ``role("admin")``, ``permission("admin")``, or ``"required"`` (anyone signed in). It is checked on
    every page and every event, like ``@app.page(auth=...)``. ``title`` names the panel (default: "Admin", in
    the visitor's language), and ``page_size`` is the rows per list page. ``diagrams`` adds a Diagrams page:
    the database's tables as an ERD and the app's pages, components and services as a UML class diagram,
    with filters (see :mod:`rational.diagrams`).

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
        diagrams: bool = True,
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
        self.pages: dict[str, _OwnPage] = {}  # by slug: see page()
        self.diagrams = diagrams
        app.page(self.path, auth=auth)(_index_page(self))
        if diagrams:
            app.page(f"{self.path}/{_DIAGRAMS}", auth=auth)(_diagrams_page(self))
            app.fastapi.add_api_route(
                f"{self.path}/{_DIAGRAMS}/{{name}}", _diagram_file(self), methods=[*READS], include_in_schema=False
            )

    def register(
        self,
        model: type,
        *,
        columns: Sequence[str] | None = None,
        fields: Sequence[str] | None = None,
        readonly: Sequence[str] = (),
        search: Sequence[str] | None = None,
        label: str | None = None,
        actions: Mapping[str, Callable[[Any], Any]] | None = None,
    ) -> ModelAdmin:
        """Add pages for ``model``: a list at ``/admin/<table>``, ``/admin/<table>/new`` and one page per row.

        ``columns`` are the list's columns (default: every column), ``fields`` what the forms edit (default:
        every column a form can edit), ``readonly`` columns shown on a row's page but not editable, and
        ``search`` the text columns the search looks in (default: all of them). Columns whose name says
        password, secret, token, hash, salt, private or api key are left out unless one of these names them.

        ``actions`` are buttons beyond edit and delete: ``{"Approve": approve}``, each ``async def
        approve(row) -> str | None`` (a message to show, or ``None``). Each appears on the row's page,
        and on the list once rows are selected, where it runs for every selected row — under the panel's
        ``auth``, and logged as ``admin.action`` with who ran it.

        Raises ``TypeError`` for a model without a single-column primary key, and ``ValueError`` for a name
        that is not a column, a field a form cannot edit, or a table whose address is taken: by another model, by
        a page of your own (:meth:`page`), or ``diagrams`` while the panel has its Diagrams page there.
        """
        spec = ModelAdmin(
            self,
            model,
            columns=columns,
            fields=fields,
            readonly=readonly,
            search=search,
            label=label,
            actions=actions,
        )
        self._check_free(spec.slug, model.__name__)
        self.models[spec.slug] = spec
        self.app.page(f"{spec.url}/new", auth=self.auth)(_new_page(spec))  # before {pk}, which would match "new"
        self.app.page(spec.url, auth=self.auth)(_list_page(spec))
        self.app.page(f"{spec.url}/{{pk:path}}", auth=self.auth)(_edit_page(spec))  # a key may hold a /
        return spec

    def page(
        self, slug: str, *, label: str | None = None, summary: Callable[[], Any] | None = None
    ) -> Callable[[P], P]:
        """Register a ``Page`` of your own in the panel, at ``/admin/<slug>``::

            @admin.page("review", label="Review", summary=waiting)
            class Review(Page):
                def render(self):
                    return admin.frame("Review", ..., here="review")

        It has a tab in the menu and a card on the panel's home page, both with ``label`` (default: the slug, as
        words). ``summary`` is a function, sync or async, that returns a line of text for the card, such as how
        many rows wait; it runs each time the home page opens. The panel's ``auth`` is checked on the page and its
        events, and the class's own ``auth``, if it has one, as well.

        Raises ``ValueError`` for a slug that is not one part of a path, or that a model or another page has.
        """
        if not _SLUG.fullmatch(slug):
            raise ValueError(f"admin.page({slug!r}): use one part of a path, of letters, digits, - and _")

        def decorator(cls: P) -> P:
            self._check_free(slug, cls.__name__)
            name, url = label or slug.replace("-", " ").replace("_", " ").strip().capitalize(), f"{self.path}/{slug}"
            both = (*needs(self.auth), *needs(getattr(cls, "auth", None)))
            self.app.page(url, title=self.title_of(name), auth=both)(cls)
            self.pages[slug] = _OwnPage(name, url, summary)
            return cls

        return decorator

    def _check_free(self, slug: str, name: str) -> None:
        if slug in self.models or slug in self.pages or (self.diagrams and slug == _DIAGRAMS):
            raise ValueError(f"{name}: the admin already has pages at {self.path}/{slug}")

    def heading(self) -> str:
        """The panel's name."""
        return self.title or render_text("rw.admin.title")

    def frame(
        self, title: str, *content: Any, actions: Sequence[Any] = (), subtitle: Any = None, here: str | None = None
    ) -> Any:
        """A page of the panel: a bar with every model and page (``here`` is the current one's slug), then the page's
        heading with its ``subtitle`` and ``actions``, then its content, centred and kept off the window's edges."""
        tabs = [_Tab(slug, m.label, m.url) for slug, m in self.models.items()]
        tabs += [_Tab(slug, p.label, p.url) for slug, p in self.pages.items()]
        if self.diagrams:
            tabs.append(_Tab(_DIAGRAMS, render_text("rw.admin.diagrams"), f"{self.path}/{_DIAGRAMS}"))
        links = [
            Link(tab.label, href=tab.url, style=_TAB_HERE if tab.slug == here else _TAB,
                 aria_current="page" if tab.slug == here else None)
            for tab in tabs
        ]  # fmt: skip
        nav = Row(
            Link(self.heading(), href=self.path, style=_BRAND),
            Row(*links, gap="xs", wrap=True),
            gap="lg",
            wrap=True,
            align="center",
            tag="nav",
            aria_label=self.heading(),
            style=_BAR_ROW,
        )
        bar = h("header", Container(nav), style=_BAR)
        heading = Column(Heading(title, level=1, style=_TITLE), *([subtitle] if subtitle is not None else []), gap="xs")
        top = Row(heading, Row(*actions, gap="sm", wrap=True), justify="between", align="end", wrap=True)
        return Column(bar, Container(Main(top, *content, style=_PAGE)), gap="none")

    def title_of(self, page: str) -> str:
        """A page's ``<title>``: what it shows, then the panel's name."""
        heading = self.heading()
        return heading if page == heading else f"{page} - {heading}"

    def diagram(
        self, view: str, *, hidden: Sequence[str] = (), kinds: Sequence[str] | None = None, names: str = ""
    ) -> Any:
        """The Diagrams page's drawing: ``view`` ``"erd"`` (the tables of the database and of every model
        registered, but ``hidden``) or ``"uml"`` (the app's ``kinds`` of class, only those matching ``names``,
        patterns separated by commas or spaces). Returns a :class:`rational.diagrams.Diagram`.

        Raises ``ValueError`` for an unknown view or kind.
        """
        from glob import escape

        from .diagrams import KINDS, erd, uml

        if view == "erd":
            sources = [self.db, *(m.model for m in self.models.values())]
            return erd(sources, exclude=[escape(t) for t in hidden] or None)
        if view == "uml":
            include = [n for n in names.replace(",", " ").split() if n]
            return uml(self.app, kinds=KINDS if kinds is None else kinds, include=include or None)
        raise ValueError(f"unknown diagram {view!r}: erd or uml")

    def record(self, event: str, spec: ModelAdmin, key: Any, user: Any, **fields: Any) -> None:
        """Log a change: what, which row, and who made it (plus whatever else the change says)."""
        self.app.logging.record(event, model=spec.model.__name__, key=str(key), user=str(user), **fields)


class _AdminPage(Page):
    noindex = True  # never in a sitemap or a search engine


def _index_page(admin: Admin) -> type[Page]:
    class AdminIndex(_AdminPage):
        counts = State[dict[str, int]](factory=dict)
        summaries = State[dict[str, str]](factory=dict)  # of the app's own pages, by slug

        async def mount(self) -> None:
            self.title = admin.title_of(admin.heading())
            self.counts = {slug: await m.repo.count() for slug, m in admin.models.items()}
            lines = {slug: await maybe_await(p.summary()) for slug, p in admin.pages.items() if p.summary}
            self.summaries = {slug: str(line) for slug, line in lines.items() if line is not None}

        def render(self) -> Any:
            cards = [
                Card(
                    Link(Heading(m.label, level=2, style=_MODEL_NAME), href=m.url),
                    Text(render_text("rw.admin.rows", count=self.counts.get(slug, 0)), muted=True),
                    Row(ButtonLink(render_text("rw.admin.add"), href=f"{m.url}/new", variant="outline", size="sm")),
                    style=_MODEL_CARD,
                )
                for slug, m in admin.models.items()
            ]
            for slug, page in admin.pages.items():
                line = self.summaries.get(slug)
                cards.append(
                    Card(
                        Link(Heading(page.label, level=2, style=_MODEL_NAME), href=page.url),
                        Text(line, muted=True) if line else None,
                        style=_MODEL_CARD,
                    )
                )
            return admin.frame(admin.heading(), Grid(*cards, min_column_width=240))

    AdminIndex.__qualname__ = "Admin.Index"
    return AdminIndex


def _diagram_view(diagram: Any, label: str) -> list[Any]:
    """A diagram drawn in the page's colours, and its Mermaid text to copy."""
    from .diagrams import Diagram

    assert isinstance(diagram, Diagram)
    if not diagram:
        return [Text(render_text("rw.admin.no_diagram"), muted=True)]
    drawing = h("div", unsafe_html(diagram.svg(background=False)), role="figure", aria_label=label, style=_DRAWING)
    source = h("details", h("summary", render_text("rw.admin.mermaid")), h("pre", diagram.mermaid(), style=_SOURCE))
    return [Card(drawing), source]


def _diagrams_page(admin: Admin) -> type[Page]:
    from .diagrams import KINDS

    class AdminDiagrams(_AdminPage):
        view = State("erd")
        hidden = State[list[str]](factory=list)  # tables left out of the ERD
        kinds = State[list[str]](factory=lambda: sorted(KINDS))
        names = State("")

        def mount(self) -> None:
            self.title = admin.title_of(render_text("rw.admin.diagrams"))

        def show(self, view: str) -> None:
            self.view = view if view in ("erd", "uml") else "erd"

        def toggle_table(self, table: str, shown: bool) -> None:
            self.hidden = sorted((set(self.hidden) - {table}) if shown else (set(self.hidden) | {table}))

        def toggle_kind(self, kind: str, shown: bool) -> None:
            self.kinds = sorted((set(self.kinds) | {kind}) if shown else (set(self.kinds) - {kind}))

        def filter(self, names: str) -> None:
            self.names = names

        def export_query(self) -> str:
            """The page's filters, for the export links."""
            if self.view == "erd":
                return urlencode([("hide", t) for t in self.hidden])
            return urlencode([("kinds", ",".join(self.kinds)), ("names", self.names)])

        def render(self) -> Any:
            from .diagrams import erd

            switch = Row(
                *[ButtonNode(render_text(f"rw.admin.{v}"), variant="primary" if self.view == v else "outline",
                             size="sm", aria_pressed="true" if self.view == v else "false",
                             on_click=lambda v=v: self.show(v))
                  for v in ("erd", "uml")],
                gap="xs",
                role="group",
                aria_label=render_text("rw.admin.diagrams"),
            )  # fmt: skip
            if self.view == "erd":
                sources = [admin.db, *(m.model for m in admin.models.values())]  # the tables of every model shown
                filters = [Checkbox(e.name, name=f"table-{e.name}", checked=e.name not in self.hidden,
                                    on_change=lambda shown, t=e.name: self.toggle_table(t, shown))
                           for e in erd(sources).entities]  # fmt: skip
                label = render_text("rw.admin.erd")
            else:
                filters = [Checkbox(render_text(f"rw.admin.{k}"), name=f"kind-{k}", checked=k in self.kinds,
                                    on_change=lambda shown, k=k: self.toggle_kind(k, shown))
                           for k in ("pages", "components", "services")]  # fmt: skip
                label = render_text("rw.admin.names")
                filters.append(Input(label, value=self.names, placeholder="Poll*, Home", on_input=self.filter,
                                     style=Style(max_width=320, width="100%")))  # fmt: skip
                label = render_text("rw.admin.uml")
            diagram = admin.diagram(self.view, hidden=self.hidden, kinds=self.kinds, names=self.names)
            tools = Row(*filters, gap="lg", wrap=True, align="end")
            base, query = f"{admin.path}/{_DIAGRAMS}/{self.view}", self.export_query()
            exports = Row(
                *[ButtonLink(render_text(f"rw.admin.export_{kind}"), href=f"{base}.{kind}?{query}",
                             variant="outline", size="sm", download=f"{self.view}.{kind}")
                  for kind in ("svg", "mmd")],
                gap="sm",
                wrap=True,
            ) if diagram else None  # fmt: skip
            title = render_text("rw.admin.diagrams")
            actions = [exports, switch] if exports else [switch]
            return admin.frame(title, tools, *_diagram_view(diagram, label), actions=actions, here=_DIAGRAMS)

    AdminDiagrams.__qualname__ = "Admin.Diagrams"
    return AdminDiagrams


_EXPORTS = {"svg": "image/svg+xml", "mmd": "text/plain"}


def _diagram_file(admin: Admin) -> Any:
    """``GET /admin/diagrams/{erd|uml}.{svg|mmd}``: the Diagrams page's drawing as a file, for those the panel
    lets in. The query holds the page's filters: ``hide`` (a table, repeated), or ``kinds`` and ``names``."""
    from starlette.requests import Request
    from starlette.responses import Response

    from .access import refusal
    from .diagrams import KINDS
    from .endpoints import NO_STORE

    async def diagram_file(name: str, request: Request) -> Response:
        ctx = await admin.app.context_for(request)
        if await refusal(ctx, admin.auth) is not None:  # as on every page of the panel
            return Response(status_code=401 if ctx.user is None else 403, headers=NO_STORE)
        view, _, kind = name.partition(".")
        if kind not in _EXPORTS or view not in ("erd", "uml"):
            return Response(status_code=404, headers=NO_STORE)
        query = request.query_params
        kinds = [k for k in query.get("kinds", ",".join(sorted(KINDS))).split(",") if k]
        try:
            diagram = admin.diagram(view, hidden=query.getlist("hide"), kinds=kinds, names=query.get("names", ""))
        except ValueError:
            return Response(status_code=400, headers=NO_STORE)
        text = diagram.svg() if kind == "svg" else diagram.mermaid()
        headers = {**NO_STORE, "Content-Disposition": f'attachment; filename="{view}.{kind}"'}
        return Response(text, media_type=f"{_EXPORTS[kind]}; charset=utf-8", headers=headers)

    # FastAPI reads the annotations, and these names are local here: give it the classes
    diagram_file.__annotations__ = {"name": str, "request": Request, "return": Response}
    return diagram_file


def _search_box(spec: ModelAdmin, query: str, on_input: Any) -> list[Any]:
    """The list's search field, if the model has text columns to look in."""
    if not spec.search:
        return []
    label = render_text("rw.admin.search")
    return [
        Input(label, value=query, type="search", placeholder=label, hide_label=True, on_input=on_input,
              style=Style(max_width=320, width="100%"))
    ]  # fmt: skip


def _status(*said: Any) -> Any:
    """What went well. It is on the page before there is anything to say (and then takes no room), because screen
    readers only read what appears in a region that they know."""
    said = tuple(text for text in said if text)
    return h("div", *map(Text, said), role="status", style=None if said else Style(position="absolute"))


def _notices(saved: bool, failed: bool, ran: str = "") -> list[Any]:
    """What became of the last save and action, for screen readers too."""
    alert = [Text(render_text("rw.admin.not_saved"), role="alert")] if failed else []
    return [_status(render_text("rw.admin.saved") if saved else None, ran), *alert]


def _status_notes(deleted: int, kept: int, ran: str) -> list[Any]:
    """What became of the last delete and action on the list, said once and for screen readers too."""
    alert = [Text(render_text("rw.admin.not_deleted", count=kept), role="alert")] if kept else []
    return [_status(render_text("rw.admin.deleted", count=deleted) if deleted else None, ran), *alert]


def _action_buttons(spec: ModelAdmin, run: Callable[[str], Any]) -> list[Any]:
    """One button per action of the model; ``run`` receives the action's label."""
    return [
        ButtonNode(label, variant="outline", size="sm", on_click=lambda label=label: run(label))
        for label in spec.actions
    ]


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
        kept = State(0)  # rows the last delete could not remove
        ran = State("")  # what the last action ran on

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
            self.deleted, self.kept = await spec.delete(self.selected, self.context.user)
            self.selected = []
            await self.load()

        async def run_selected(self, name: str) -> None:
            """Run one action for every selected row; rows deleted while it ran are skipped."""
            done = await spec.run_all(name, self.selected, self.context.user)
            self.selected = []
            await self.load()
            self.ran = render_text("rw.admin.action_rows", count=done) if done else ""

        def render(self) -> Any:
            view = grid_view(columns, page=self.page, page_size=admin.page_size, sort=self.sort or None)
            delete = ButtonNode(
                render_text("rw.admin.delete_selected"),
                variant="danger",
                size="sm",
                on_click=[js.confirm(render_text("rw.admin.confirm_delete")), self.delete_selected],
            )
            bulk = _action_buttons(spec, self.run_selected)
            tools = Row(
                *_search_box(spec, self.query, self.search),
                *([*bulk, delete] if self.selected else []),  # only once there is something to act on
                justify="between",
                align="center",
                wrap=True,
            )
            notice = _status_notes(self.deleted, self.kept, self.ran)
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
            add = ButtonLink(render_text("rw.admin.add"), href=f"{spec.url}/new")
            count = Text(render_text("rw.admin.rows", count=self.total), muted=True)
            return admin.frame(spec.label, tools, *notice, grid, actions=[add], subtitle=count, here=spec.slug)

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
            return admin.frame(
                render_text("rw.admin.new", name=spec.label), *refused, Card(form, style=_PANEL), back, here=spec.slug
            )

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
        ran = State("")  # the message of the last action, if it gave one

        async def mount(self) -> None:
            self.title = admin.title_of(f"{spec.label} {self.pk}")
            await self.load()

        async def load(self) -> None:
            row = await spec.repo.get(spec.key_of(self.pk))
            if row is None:
                raise NotFound
            self.values = spec.values(row)
            self.shown = {f.label: _plain(getattr(row, f.name)) for f in spec.readonly}

        async def save(self, data: BaseModel) -> None:
            key = spec.key_of(self.pk)
            row = await spec.save(key, data, self.values)
            self.saved, self.failed = row is not None, row is None
            if row is not None:
                admin.record("admin.saved", spec, key, self.context.user)
                self.values = spec.values(row)

        async def remove(self) -> None:
            _gone, kept = await spec.delete([spec.key_of(self.pk)], self.context.user)
            if kept:
                self.saved, self.failed = False, True
                return
            self.navigate(spec.url)

        async def run_action(self, name: str) -> None:
            """Run one of the model's actions on this row, and show what it says; the row may have changed."""
            self.ran = (await spec.run(name, self.pk, self.context.user)) or render_text("rw.admin.action_done")
            await self.load()

        def render(self) -> Any:
            facts = Row(
                *[Text(Text(name, tag="strong"), " ", "" if v is None else str(v), muted=True)
                  for name, v in self.shown.items()],
                gap="lg",
                wrap=True,
            )  # fmt: skip
            notes = _notices(self.saved, self.failed, self.ran)
            form = ModelForm(
                spec.edit_form, values=self.values, on_submit=self.save, submit_label=render_text("rw.admin.save")
            )
            acts = _action_buttons(spec, self.run_action)
            delete = ButtonNode(
                render_text("rw.admin.delete"),
                variant="danger",
                size="sm",
                on_click=[js.confirm(render_text("rw.admin.confirm_delete")), self.remove],
            )
            back = Link(render_text("rw.admin.back"), href=spec.url)
            panel = Card(*notes, form, style=_PANEL)
            footer = Row(back, Row(*acts, delete, gap="sm", wrap=True), justify="between", align="center", style=_PANEL)
            title = f"{spec.label} {self.pk}"
            return admin.frame(title, panel, footer, subtitle=facts if self.shown else None, here=spec.slug)

    AdminEdit.save.__annotations__["data"] = spec.edit_form
    AdminEdit.__qualname__ = f"Admin.Edit[{spec.slug}]"
    return AdminEdit
