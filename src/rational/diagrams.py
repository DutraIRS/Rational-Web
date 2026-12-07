"""Diagrams of an app, drawn from its code: an ERD of its database tables and a UML class diagram of its
pages, components and services.

Each diagram comes out as Mermaid text (GitHub, GitLab and most docs tools draw it) or as a standalone
SVG drawn here, in pure Python, with no Graphviz, Node or network::

    from rational.diagrams import erd, uml

    Path("erd.svg").write_text(erd(app).svg())
    Path("uml.mmd").write_text(uml(app, kinds={"pages", "services"}, exclude=["*Test*"]).mermaid())

``python app.py --diagrams docs/diagrams`` writes both, and the admin panel shows them on its Diagrams page.
"""

from __future__ import annotations

import inspect
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from . import markers

if TYPE_CHECKING:
    from .app import App

__all__ = ["KINDS", "Diagram", "Entity", "Relation", "erd", "uml", "write_diagrams"]

KINDS = frozenset({"pages", "components", "services"})
"""What a UML diagram can show."""

_FRAMEWORK = ("rational.", "rational")


@dataclass
class Entity:
    """A box of a diagram: a table, or a class.

    ``fields`` are ``(marker, name, type)``: for a table the marker is its keys (``PK``, ``FK``, ``UK``), for a
    class ``+`` for a prop and ``-`` for a piece of state. ``methods`` are ready to print (``vote(option: str)``)
    and ``notes`` are lines shown under the name, such as a page's route or a service's endpoints.
    """

    name: str
    stereotype: str | None = None
    fields: list[tuple[str, str, str]] = field(default_factory=list)
    methods: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class Relation:
    """A line between two boxes.

    ``kind`` is ``"many-to-one"``, ``"maybe-one"`` (a foreign key that may be empty), ``"one-to-one"``,
    ``"inherits"`` (``target`` is the base class) or ``"uses"``.
    """

    source: str
    target: str
    kind: str
    label: str = ""


@dataclass
class Diagram:
    """A diagram: its boxes and the lines between them. Draw it with :meth:`mermaid` or :meth:`svg`."""

    kind: Literal["erd", "uml"]
    entities: list[Entity]
    relations: list[Relation]

    def __bool__(self) -> bool:
        return bool(self.entities)

    def mermaid(self) -> str:
        """The diagram as Mermaid text (``erDiagram`` or ``classDiagram``)."""
        return _erd_mermaid(self) if self.kind == "erd" else _uml_mermaid(self)

    def svg(self, *, background: bool = True) -> str:
        """The diagram as an SVG document.

        By default it stands on its own: a background, light or dark with the viewer's system. With
        ``background=False`` it is transparent and drawn in the surrounding text colour, for a page's theme.
        """
        return _Drawing(self).svg(background=background)


# -- choosing what to show ---------------------------------------------------------------------------


def _matches(name: str, include: Sequence[str] | None, exclude: Sequence[str] | None) -> bool:
    """Whether ``name`` passes the filters: shell-style patterns (``Poll*``), matched without case."""
    low = name.lower()
    if include and not any(fnmatchcase(low, p.lower()) for p in include):
        return False
    return not (exclude and any(fnmatchcase(low, p.lower()) for p in exclude))


def _is_framework(cls: type) -> bool:
    module = getattr(cls, "__module__", "") or ""
    return module == "rational" or module.startswith("rational.")


# -- ERD ------------------------------------------------------------------------------------------------


def _metadatas(source: Any) -> list[Any]:
    """The SQLAlchemy ``MetaData`` objects behind an app, a database, a declarative base, a model or a list."""
    from sqlalchemy import MetaData
    from sqlalchemy.orm import DeclarativeBase

    if isinstance(source, MetaData):
        return [source]
    if isinstance(source, type) and hasattr(source, "metadata") and isinstance(source.metadata, MetaData):
        return [source.metadata]
    if hasattr(source, "routes") and hasattr(source, "services"):  # an App
        found = [source.db.metadata] if getattr(source, "db", None) is not None else []
        bases: list[type] = list(DeclarativeBase.__subclasses__())
        while bases:  # every declarative base and model imported, for apps that keep their own Base
            base = bases.pop()
            bases.extend(base.__subclasses__())
            found.append(base.metadata)  # type: ignore[attr-defined]  # every declarative base has one
        return found
    if hasattr(source, "metadata") and isinstance(source.metadata, MetaData):  # a Database
        return [source.metadata]
    if isinstance(source, Iterable) and not isinstance(source, (str, bytes)):
        return [m for item in source for m in _metadatas(item)]
    raise TypeError(f"cannot find database tables in {source!r}: pass an App, a Database, a MetaData or models")


def _type_name(column: Any) -> str:
    from sqlalchemy.exc import CompileError, UnsupportedCompilationError

    try:
        return str(column.type)
    except (CompileError, UnsupportedCompilationError, NotImplementedError):  # a type no dialect here can print
        return type(column.type).__name__


def erd(source: Any, *, include: Sequence[str] | None = None, exclude: Sequence[str] | None = None) -> Diagram:
    """The entity-relationship diagram of the tables behind ``source``.

    ``source`` is an :class:`~rational.App` (its database's tables, and those of every declarative base it
    imported), a :class:`~rational.backend.database.Database`, a ``MetaData``, a declarative base or model, or
    a list of them. ``include`` and ``exclude`` are table-name patterns such as ``"audit_*"``.
    """
    tables: dict[str, Any] = {}
    seen: set[int] = set()
    for metadata in _metadatas(source):
        if id(metadata) in seen:
            continue
        seen.add(id(metadata))
        for table in metadata.sorted_tables:
            if _matches(table.name, include, exclude):
                tables.setdefault(table.name, table)
    entities, relations = [], []
    for name, table in tables.items():
        rows = []
        for column in table.columns:
            keys = [k for k, on in (("PK", column.primary_key), ("FK", column.foreign_keys),
                                    ("UK", column.unique and not column.primary_key)) if on]  # fmt: skip
            rows.append((",".join(keys), column.name, _type_name(column)))
        entities.append(Entity(name, fields=rows))
        for fk in sorted(table.foreign_keys, key=lambda f: f.parent.name):
            target = fk.column.table.name
            if target not in tables:
                continue
            column = fk.parent
            kind = "one-to-one" if column.unique or column.primary_key else (
                "maybe-one" if column.nullable else "many-to-one")  # fmt: skip
            relations.append(Relation(name, target, kind, column.name))
    return Diagram("erd", entities, relations)


_MERMAID_ENDS = {"many-to-one": "}o--||", "maybe-one": "}o--o|", "one-to-one": "|o--||"}


def _mermaid_word(text: str) -> str:
    """A Mermaid-safe word: letters, digits and underscores."""
    word = re.sub(r"\W+", "_", text).strip("_")
    return word or "_"


def _erd_mermaid(diagram: Diagram) -> str:
    out = ["erDiagram"]
    for entity in diagram.entities:
        out.append(f"    {_mermaid_word(entity.name)} {{")
        for keys, name, kind in entity.fields:
            out.append(f"        {_mermaid_word(kind)} {_mermaid_word(name)}{' ' + keys if keys else ''}")
        out.append("    }")
    for r in diagram.relations:
        label = (r.label or "has").replace('"', "'")
        out.append(f'    {_mermaid_word(r.source)} {_MERMAID_ENDS[r.kind]} {_mermaid_word(r.target)} : "{label}"')
    return "\n".join(out) + "\n"


# -- UML ------------------------------------------------------------------------------------------------


def _subclasses(base: type) -> list[type]:
    found: list[type] = []
    stack: list[type] = list(base.__subclasses__())
    while stack:
        cls = stack.pop()
        stack.extend(cls.__subclasses__())
        found.append(cls)
    return found


def _own_annotations(cls: type) -> dict[str, Any]:
    try:
        return inspect.get_annotations(cls)
    except Exception:  # noqa: BLE001  (an annotation that fails to evaluate: show the class without it)
        return {}


def _annotation(cls: type, name: str) -> str:
    for klass in cls.__mro__:
        raw = _own_annotations(klass).get(name)
        if raw is not None:
            return _type_text(raw)
    return ""


def _type_text(annotation: Any) -> str:
    """An annotation as written: ``int``, ``list[str]``, ``Poll | None``."""
    if isinstance(annotation, str):
        return annotation
    if isinstance(annotation, type) and not getattr(annotation, "__args__", None):
        return annotation.__name__
    return str(annotation).replace("typing.", "")


def _short_type(text: str) -> str:
    """``State[list[str]]`` -> ``list[str]``; module paths dropped."""
    text = re.sub(r"\b[\w.]+\.(\w+)", r"\1", text.strip("'\""))
    match = re.fullmatch(r"(?:ClassVar|State)\[(.*)\]", text)
    return match.group(1) if match else text


def _signature(func: Any) -> str:
    try:
        sig = inspect.signature(func)
    except (TypeError, ValueError):
        return f"{func.__name__}()"
    params = []
    for p in list(sig.parameters.values()):
        if p.name in ("self", "cls"):
            continue
        ann = "" if p.annotation is inspect.Parameter.empty else f": {_short_type(_type_text(p.annotation))}"
        prefix = "*" if p.kind is p.VAR_POSITIONAL else "**" if p.kind is p.VAR_KEYWORD else ""
        params.append(f"{prefix}{p.name}{ann}")
    returns = sig.return_annotation
    ret = "" if returns is inspect.Signature.empty else f" {_short_type(_type_text(returns))}"
    return f"{func.__name__}({', '.join(params)}){ret}"


def _framework_names() -> frozenset[str]:
    """Names every page, component or service has from the framework: not worth a line in each box."""
    from .backend.services import Service
    from .component import Component, Page

    names: set[str] = set()
    for base in (Component, Page, Service):
        for klass in base.__mro__:
            names.update(klass.__dict__)
    return frozenset(names) - {"__init__"}


def _class_entity(cls: type, stereotype: str, skip: frozenset[str]) -> Entity:
    from .state import State

    entity = Entity(cls.__name__, stereotype)
    for name, default in getattr(cls, "_rw_props", {}).items():
        if name in vars(cls) or name in _own_annotations(cls):
            entity.fields.append(("+", name, _short_type(_annotation(cls, name)) or _value_type(default)))
    for name, value in vars(cls).items():
        if isinstance(value, State):
            kind = _short_type(_annotation(cls, name)) or _state_type(value)
            entity.fields.append(("-", name, kind))
    for name, value in vars(cls).items():
        func = value.__func__ if isinstance(value, (staticmethod, classmethod)) else value
        if name.startswith("_") or name in skip or not inspect.isfunction(func):
            continue
        entity.methods.append(_signature(func))
    return entity


def _state_type(state: Any) -> str:
    """The type of a piece of state: ``State[int](...)``'s ``int``, else its default's or factory's type."""
    import typing

    args = typing.get_args(getattr(state, "__orig_class__", None))
    if args:
        return _short_type(_type_text(args[0]))
    factory = getattr(state, "factory", None)
    if isinstance(factory, type) and factory.__module__ == "builtins":
        return factory.__name__
    return _value_type(getattr(state, "default", None))


def _value_type(value: Any) -> str:
    if value is None or not hasattr(value, "__class__") or type(value).__module__ != "builtins":
        return ""
    return type(value).__name__


def _source(cls: type) -> str:
    try:
        return inspect.getsource(cls)
    except (OSError, TypeError):
        return ""


def uml(  # noqa: C901  (one pass over each kind of class: splitting it would hide the order of the boxes)
    app: App,
    *,
    kinds: Iterable[str] = KINDS,
    include: Sequence[str] | None = None,
    exclude: Sequence[str] | None = None,
    framework: bool = False,
) -> Diagram:
    """The UML class diagram of ``app``: its pages (with their routes), the components they use, and its
    services (with their endpoints), each with its props (``+``), state (``-``) and methods.

    ``kinds`` chooses among ``"pages"``, ``"components"`` and ``"services"``. ``include`` and ``exclude`` are
    class-name patterns such as ``"Poll*"``. The framework's own classes, such as the admin panel's pages, are
    left out unless ``framework=True``. Lines show inheritance and use (a class that names another).

    Raises ``ValueError`` for an unknown kind.
    """
    from .component import Component, Page

    chosen = set(kinds)
    if unknown := chosen - KINDS:
        raise ValueError(f"unknown diagram kind {', '.join(sorted(unknown))}: choose from {', '.join(sorted(KINDS))}")

    def wanted(cls: type) -> bool:
        return (framework or not _is_framework(cls)) and _matches(cls.__name__, include, exclude)

    routes: dict[type, list[str]] = {}
    for path, route in app.routes.items():
        routes.setdefault(route.page, []).append(path)
    pages = [cls for cls in routes if wanted(cls)]
    services = [cls for cls in dict.fromkeys(app.services) if wanted(cls)]

    candidates = {cls.__name__: cls for cls in _subclasses(Component)
                  if not issubclass(cls, Page) and wanted(cls) and "<locals>" not in cls.__qualname__}  # fmt: skip
    components = _used_components(candidates, [*routes, *app.services])

    shown: list[tuple[type, str]] = []
    if "pages" in chosen:
        shown += [(cls, "page") for cls in pages]
    if "components" in chosen:
        client = [c for c in components if getattr(c, "_rw_client", False)]
        shown += [(cls, "client component" if cls in client else "component")
                  for cls in sorted(components, key=lambda c: c.__name__)]  # fmt: skip
    if "services" in chosen:
        shown += [(cls, "service") for cls in services]

    skip = _framework_names()
    entities: list[Entity] = []
    for cls, stereotype in shown:
        entity = _class_entity(cls, stereotype, skip)
        if stereotype == "page":
            entity.notes = list(routes.get(cls, []))
        elif stereotype == "service":
            entity.notes = _endpoints(app, cls)
        entities.append(entity)

    names = {cls.__name__: cls for cls, _ in shown}
    relations: list[Relation] = []
    for cls, _ in shown:
        bases = {b.__name__ for b in cls.__mro__[1:] if b.__name__ in names and names[b.__name__] is b}
        relations += [Relation(cls.__name__, base, "inherits") for base in sorted(bases)]
        source = _source(cls)
        for name in names:
            if name != cls.__name__ and name not in bases and re.search(rf"\b{re.escape(name)}\b", source):
                relations.append(Relation(cls.__name__, name, "uses"))
    return Diagram("uml", entities, relations)


def _used_components(candidates: dict[str, type], roots: list[type]) -> set[type]:
    """The components in the modules of ``roots`` (the app's pages and services), and those they name,
    transitively."""
    modules = {cls.__module__ for cls in roots}
    components = {cls for cls in candidates.values() if cls.__module__ in modules}
    queue = [*roots, *components]
    while queue:
        source = _source(queue.pop())
        for name, cls in candidates.items():
            if cls not in components and re.search(rf"\b{re.escape(name)}\b", source):
                components.add(cls)
                queue.append(cls)
    return components


def _endpoints(app: Any, cls: type) -> list[str]:
    """``GET /api/polls/get`` for each ``@remote`` method of a service."""
    from .backend.services import service_slug

    prefix = getattr(app, "api_prefix", "/api")
    out = []
    for name, func in inspect.getmembers(cls, inspect.isfunction):
        spec = getattr(func, markers.REMOTE, None)
        if spec is not None:
            path = spec.path or f"{prefix}/{service_slug(cls)}/{name.replace('_', '-')}"
            out.append(f"{spec.method} {path}")
    return out


def _mermaid_type(text: str) -> str:
    """Mermaid writes generics with tildes: ``list[str]`` -> ``list~str~``."""
    return re.sub(r"[\[\]]", "~", text).replace("{", "(").replace("}", ")")


def _uml_mermaid(diagram: Diagram) -> str:
    out = ["classDiagram"]
    for e in diagram.entities:
        out.append(f"    class {e.name} {{")
        if e.stereotype:
            out.append(f"        <<{e.stereotype}>>")
        out += [f"        +{_mermaid_type(note)}" for note in e.notes]
        out += [f"        {m}{name}{': ' + _mermaid_type(kind) if kind else ''}" for m, name, kind in e.fields]
        out += [f"        +{_mermaid_type(method)}" for method in e.methods]
        out.append("    }")
    for r in diagram.relations:
        arrow = "<|--" if r.kind == "inherits" else "<.."
        out.append(f"    {r.target} {arrow} {r.source}")
    return "\n".join(out) + "\n"


# -- SVG ------------------------------------------------------------------------------------------------

_FONT = 13
_CHAR = _FONT * 0.6  # monospace advance
_LINE = 19
_PAD = 12
_HEAD = 34
_GAP_X = 48
_GAP_Y = 76
_MAX_ROW = 1500
_MARGIN = 32

# Colours come from currentColor and the system's Canvas colour, set as attributes: the drawing follows the
# theme of the page it sits in, and needs no <style> (a page's Content-Security-Policy may refuse one).
_ATTRS = {
    "box": 'fill="none" stroke="currentColor" stroke-opacity="0.35"',
    "head": 'fill="currentColor" fill-opacity="0.07"',
    "sep": 'stroke="currentColor" stroke-opacity="0.35"',
    "name": 'font-weight="700" font-size="14"',
    "muted": 'fill-opacity="0.62"',
    "key": 'font-weight="700" fill-opacity="0.8"',
    "edge": 'fill="none" stroke="currentColor" stroke-opacity="0.55" stroke-width="1.4"',
    "uses": 'stroke-dasharray="6 4"',
    "mark": 'fill="none" stroke="currentColor" stroke-opacity="0.75" stroke-width="1.4"',
    "label": 'font-size="11" fill-opacity="0.62"',
}
_FONT_FAMILY = "ui-monospace, 'SF Mono', 'Cascadia Code', Menlo, Consolas, monospace"
# Only a file on its own gets colours: light or dark with the viewer's system.
_STANDALONE = (
    "svg{color:#0f172a;background:#ffffff}@media (prefers-color-scheme:dark){svg{color:#e2e8f0;background:#0b1020}}"
)


def _attributes(match: re.Match[str]) -> str:
    """``class="mark hollow"`` -> the attributes of each class, a later class winning over an earlier one."""
    merged: dict[str, str] = {}
    for name in match.group(1).split():
        merged.update(re.findall(r'([\w-]+)="([^"]*)"', _ATTRS[name]))
    return " ".join(f'{k}="{v}"' for k, v in merged.items())


# Each marker sits past the end of its line, between the line and the box, and draws its own stem: lines stop
# _MARK short of a box, so nothing has to be painted over.
_MARK = 16
_MARKERS = (
    "<defs>"
    + "".join(
        f'<marker id="rwd-{name}" viewBox="0 0 16 16" refX="0" refY="8" markerWidth="16" markerHeight="16" '
        f'orient="auto-start-reverse" markerUnits="userSpaceOnUse">{shape}</marker>'
        for name, shape in {
            "one": '<path class="mark" d="M0 8H16M9 2V14M13 2V14"/>',
            "maybe": '<path class="mark" d="M0 8H4.5M11.5 8H16M14 2V14"/><circle class="mark" cx="8" cy="8" r="3.5"/>',
            "many": '<path class="mark" d="M0 8H16M4 8L16 2M4 8L16 14"/>',
            "inherits": '<path class="mark" d="M0 1L15 8L0 15Z"/>',
            "uses": '<path class="mark" d="M0 8H15M4 2L15 8L4 14"/>',
        }.items()
    )
    + "</defs>"
)

# relation kind -> (marker at the source end, marker at the target end, css class)
_ENDS = {
    "many-to-one": ("rwd-many", "rwd-one", ""),
    "maybe-one": ("rwd-many", "rwd-maybe", ""),
    "one-to-one": ("rwd-maybe", "rwd-one", ""),
    "inherits": (None, "rwd-inherits", ""),
    "uses": (None, "rwd-uses", " uses"),
}


@dataclass
class _Box:
    entity: Entity
    lines: list[tuple[str, str]]  # (css class, text) under the header
    width: float
    height: float
    x: float = 0.0
    y: float = 0.0

    @property
    def cx(self) -> float:
        return self.x + self.width / 2

    @property
    def cy(self) -> float:
        return self.y + self.height / 2


def _toward(x: float, y: float, tx: float, ty: float, distance: float) -> tuple[float, float]:
    """The point ``distance`` from (x, y) on the way to (tx, ty)."""
    length = ((tx - x) ** 2 + (ty - y) ** 2) ** 0.5
    if length <= distance:
        return x, y
    return x + (tx - x) * distance / length, y + (ty - y) * distance / length


def _crosses(box: _Box, x1: float, y1: float, x2: float, y2: float) -> bool:
    """Whether the segment (x1, y1)-(x2, y2) passes through ``box`` (with a small margin)."""
    left, right, top, bottom = box.x - 6, box.x + box.width + 6, box.y - 6, box.y + box.height + 6
    t0, t1 = 0.0, 1.0
    dx, dy = x2 - x1, y2 - y1
    for p, q in ((-dx, x1 - left), (dx, right - x1), (-dy, y1 - top), (dy, bottom - y1)):
        if p == 0:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


class _Drawing:
    """Lays a diagram out in rows (tables that others point to, or pages, first) and draws it."""

    def __init__(self, diagram: Diagram) -> None:
        self.diagram = diagram
        self.boxes = {e.name: self._box(e) for e in diagram.entities}
        self._layout()

    def _box(self, e: Entity) -> _Box:
        lines: list[tuple[str, str]] = [("muted", note) for note in e.notes]
        if self.diagram.kind == "erd":
            lines += [("field", f"{keys:<6}{name}  {kind}") for keys, name, kind in e.fields]
        else:
            lines += [("field", f"{m} {name}{': ' + kind if kind else ''}") for m, name, kind in e.fields]
            lines += [("method", f"+ {method}") for method in e.methods]
        title = [e.name] + ([f"«{e.stereotype}»"] if e.stereotype else [])
        width = max([len(t) for t in title] + [len(text) for _, text in lines] + [12]) * _CHAR + 2 * _PAD
        head = _HEAD + (14 if e.stereotype else 0)
        height = head + (len(lines) * _LINE + _PAD if lines else 0)
        return _Box(e, lines, round(width), height)

    def _layers(self) -> list[list[str]]:
        names = list(self.boxes)
        if self.diagram.kind == "uml":
            order = {"page": 0, "component": 1, "client component": 1, "service": 2}
            layers: dict[int, list[str]] = {}
            for name in names:
                layers.setdefault(order.get(self.boxes[name].entity.stereotype or "", 1), []).append(name)
            return [layers[k] for k in sorted(layers)]
        # ERD: a table sits one row below the deepest table it points to
        points: dict[str, set[str]] = {n: set() for n in names}
        for r in self.diagram.relations:
            if r.source != r.target:
                points[r.source].add(r.target)
        depth: dict[str, int] = {}

        def level(name: str, trail: frozenset[str]) -> int:
            if name not in depth:
                targets = [t for t in points[name] if t not in trail]
                depth[name] = 1 + max((level(t, trail | {name}) for t in targets), default=-1)
            return depth[name]

        rows: dict[int, list[str]] = {}
        for name in names:
            rows.setdefault(level(name, frozenset()), []).append(name)
        return [rows[k] for k in sorted(rows)]

    def _layout(self) -> None:
        neighbours: dict[str, set[str]] = {n: set() for n in self.boxes}
        for r in self.diagram.relations:
            neighbours[r.source].add(r.target)
            neighbours[r.target].add(r.source)
        rows: list[list[str]] = []
        placed: dict[str, float] = {}
        for layer in self._layers():
            # order a layer by where its neighbours above sit, so lines cross less
            def where(name: str) -> tuple[float, str]:
                xs = [placed[n] for n in neighbours[name] if n in placed]
                return (sum(xs) / len(xs) if xs else float("inf"), name)

            row: list[str] = []
            width = 0.0
            for name in sorted(layer, key=where):
                w = self.boxes[name].width
                if row and width + _GAP_X + w > _MAX_ROW:
                    rows.append(row)
                    row, width = [], 0.0
                width += (_GAP_X if row else 0) + w
                row.append(name)
                placed[name] = len(row)
            if row:
                rows.append(row)
        widths = [sum(self.boxes[n].width for n in row) + _GAP_X * (len(row) - 1) for row in rows]
        self.width = (max(widths) if widths else 200) + 2 * _MARGIN
        y = float(_MARGIN)
        for row, row_width in zip(rows, widths, strict=True):
            x = _MARGIN + (self.width - 2 * _MARGIN - row_width) / 2
            for name in row:
                box = self.boxes[name]
                box.x, box.y = x, y
                x += box.width + _GAP_X
            y += max(self.boxes[n].height for n in row) + _GAP_Y
        self.height = y - _GAP_Y + _MARGIN if rows else 120

    @staticmethod
    def _edge_point(box: _Box, tx: float, ty: float) -> tuple[float, float]:
        """Where the line from ``box``'s centre towards (tx, ty) leaves the box."""
        dx, dy = tx - box.cx, ty - box.cy
        if dx == 0 and dy == 0:
            return box.cx, box.cy
        sx = (box.width / 2) / abs(dx) if dx else float("inf")
        sy = (box.height / 2) / abs(dy) if dy else float("inf")
        s = min(sx, sy)
        return box.cx + dx * s, box.cy + dy * s

    def _relation(self, r: Relation) -> str:
        a, b = self.boxes[r.source], self.boxes[r.target]
        start, end, css = _ENDS[r.kind]
        marks = (f' marker-start="url(#{start})"' if start else "") + f' marker-end="url(#{end})"'
        if a is b:  # a table that points to itself: a loop on its right
            x, y = a.x + a.width, a.y + _HEAD / 2
            d = f"M{x + _MARK:.1f} {y:.1f}h14v{_HEAD:.1f}h-14"
            label = f'<text class="label" x="{x + 32:.1f}" y="{y + _HEAD / 2 + 4:.1f}">{escape(r.label)}</text>'
            return f'<path class="edge{css}" d="{d}"{marks}/>' + (label if r.label else "")
        x1, y1 = self._edge_point(a, b.cx, b.cy)
        x2, y2 = self._edge_point(b, a.cx, a.cy)
        middle = ""
        if blocking := [o for o in self.boxes.values() if o is not a and o is not b and _crosses(o, x1, y1, x2, y2)]:
            # go round the boxes in the way, on the side nearer the straight line
            left = min(o.x for o in blocking) - _GAP_X / 2
            right = max(o.x + o.width for o in blocking) + _GAP_X / 2
            side = left if abs(left - (x1 + x2) / 2) <= abs(right - (x1 + x2) / 2) else right
            top = min(o.y for o in blocking) - 12
            bottom = max(o.y + o.height for o in blocking) + 12
            (ya, yb) = (top, bottom) if y1 <= y2 else (bottom, top)
            x1, y1 = self._edge_point(a, side, ya)
            x2, y2 = self._edge_point(b, side, yb)
            middle = f"L{side:.1f} {ya:.1f}L{side:.1f} {yb:.1f}"
        if start:
            x1, y1 = _toward(x1, y1, *((side, ya) if middle else (x2, y2)), _MARK)
        x2, y2 = _toward(x2, y2, *((side, yb) if middle else (x1, y1)), _MARK)
        out = f'<path class="edge{css}" d="M{x1:.1f} {y1:.1f}{middle}L{x2:.1f} {y2:.1f}"{marks}/>'
        if r.label:
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            out += f'<text class="label" x="{mx + 6:.1f}" y="{my - 6:.1f}">{escape(r.label)}</text>'
        return out

    def _draw_box(self, box: _Box) -> str:
        e = box.entity
        head = _HEAD + (14 if e.stereotype else 0)
        x, y, w = box.x, box.y, box.width
        parts = [
            f"<g><title>{escape(e.name)}</title>",
            f'<rect class="box" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{box.height:.1f}" rx="8"/>',
            f'<path class="head" d="M{x + 0.5:.1f} {y + head:.1f}V{y + 8:.1f}q0-7.5 7.5-7.5H{x + w - 8:.1f}'
            f'q7.5 0 7.5 7.5V{y + head:.1f}Z"/>',
        ]
        ty = y + 22
        if e.stereotype:
            parts.append(f'<text class="muted" x="{x + w / 2:.1f}" y="{ty - 4:.1f}" text-anchor="middle" '
                         f'font-size="11">«{escape(e.stereotype)}»</text>')  # fmt: skip
            ty += 14
        name = escape(e.name)
        parts.append(f'<text class="name" x="{x + w / 2:.1f}" y="{ty:.1f}" text-anchor="middle">{name}</text>')
        if box.lines:
            parts.append(f'<line class="sep" x1="{x:.1f}" y1="{y + head:.1f}" x2="{x + w:.1f}" y2="{y + head:.1f}"/>')
        ly = y + head + _LINE
        for css, text in box.lines:
            if self.diagram.kind == "erd" and css == "field" and text[:6].strip():
                keys, rest = text[:6], text[6:]
                parts.append(f'<text x="{x + _PAD:.1f}" y="{ly:.1f}" xml:space="preserve"><tspan class="key">'
                             f'{escape(keys)}</tspan>{escape(rest)}</text>')  # fmt: skip
            else:
                cls = ' class="muted"' if css == "muted" else ""
                parts.append(f'<text{cls} x="{x + _PAD:.1f}" y="{ly:.1f}" xml:space="preserve">{escape(text)}</text>')
            ly += _LINE
        parts.append("</g>")
        return "".join(parts)

    def svg(self, *, background: bool) -> str:
        w, h = round(self.width), round(self.height)
        title = "Entity-relationship diagram" if self.diagram.kind == "erd" else "Class diagram"
        out = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" '
            f'aria-label="{title}" fill="currentColor" font-family="{_FONT_FAMILY}" font-size="{_FONT}">',
            f"<title>{title}</title>" + (f"<style>{_STANDALONE}</style>" if background else "") + _MARKERS,
        ]
        out += [self._relation(r) for r in self.diagram.relations]
        out += [self._draw_box(b) for b in self.boxes.values()]
        out.append("</svg>")
        return re.sub(r'class="([^"]+)"', _attributes, "\n".join(out)) + "\n"


# -- files ----------------------------------------------------------------------------------------------


def write_diagrams(
    app: App,
    directory: str | Path,
    *,
    kinds: Iterable[str] = KINDS,
    include: Sequence[str] | None = None,
    exclude: Sequence[str] | None = None,
) -> list[Path]:
    """Write ``erd.mmd``, ``erd.svg``, ``uml.mmd`` and ``uml.svg`` for ``app`` into ``directory``.

    The ERD is skipped when the app has no tables. ``include`` and ``exclude`` filter both diagrams (table
    and class names), ``kinds`` the UML. Returns the files written.
    """
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    diagrams: Mapping[str, Diagram] = {
        "erd": _erd_or_empty(app, include, exclude),
        "uml": uml(app, kinds=kinds, include=include, exclude=exclude),
    }
    for name, diagram in diagrams.items():
        if not diagram:
            continue
        for suffix, text in ((".mmd", diagram.mermaid()), (".svg", diagram.svg())):
            path = target / f"{name}{suffix}"
            path.write_text(text, encoding="utf-8", newline="\n")
            written.append(path)
    return written


def _erd_or_empty(app: Any, include: Sequence[str] | None, exclude: Sequence[str] | None) -> Diagram:
    if "sqlalchemy" not in sys.modules:  # the app uses no database: nothing to import or draw
        return Diagram("erd", [], [])
    return erd(app, include=include, exclude=exclude)
