"""Devtools for ``--dev``: what a page view holds on the server, for the panel that ``dev.js`` shows.

``GET /_rational/dev/inspect?page=<id>`` answers with the page's component tree (each component's class,
where it is defined, its props, its state and its event handlers) and the names of its handlers, so the
panel can say which method an update ran. It exists in debug mode only: in production it is a 404.
"""

from __future__ import annotations

import contextlib
import inspect
import json
import reprlib
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .state import MISSING, State, json_plain

if TYPE_CHECKING:
    from .component import Component
    from .runtime import PageRuntime

MAX_JSON = 4000  # characters: a bigger value is shown as its (shortened) repr

_repr = reprlib.Repr()
_repr.maxstring = 200
_repr.maxother = 200
_repr.maxlist = _repr.maxdict = 20


def preview(value: Any) -> Any:
    """A value as JSON for the panel: JSON data as it is, anything else (or anything big) as ``{"repr": ...}``."""
    if json_plain(value):
        text = json.dumps(value, default=str)
        if len(text) <= MAX_JSON:
            return value
    return {"repr": _repr.repr(value)}


def where(cls: type) -> str | None:
    """``path/to/file.py:12``, where ``cls`` is defined, relative to the working directory when it is inside it."""
    try:
        file = inspect.getsourcefile(cls)
        line = inspect.getsourcelines(cls)[1]
    except (OSError, TypeError):
        return None
    if file is None:
        return None
    path = Path(file)
    with contextlib.suppress(ValueError):  # outside the project: the full path
        path = path.resolve().relative_to(Path.cwd())
    return f"{path.as_posix()}:{line}"


def state_of(comp: Component) -> dict[str, Any]:
    """The component's state, read without side effects: nothing is tracked, nothing initialized."""
    out: dict[str, Any] = {}
    for klass in reversed(type(comp).__mro__):
        for name, value in vars(klass).items():
            if not isinstance(value, State):
                continue
            try:
                store, key, _cell = value._locate(comp)
            except RuntimeError:  # page state of an unmounted component
                continue
            current = store.get(key, MISSING)
            out[name] = {"repr": "(not read yet)"} if current is MISSING else preview(current)
    return out


def snapshot(runtime: PageRuntime) -> dict[str, Any]:
    """The page view's component tree, state and handlers, as JSON data."""
    handlers = {
        hid: {"component": comp.cid, "method": getattr(fn, "__name__", repr(fn)), "event": event}
        for hid, (comp, fn, event) in runtime.handlers.items()
    }
    components = []
    for cid, comp in runtime.components.items():
        cls = type(comp)
        components.append(
            {
                "id": cid,
                "parent": runtime.parent.get(cid),
                "name": cls.__qualname__,
                "module": cls.__module__,
                "where": where(cls),
                "key": comp.key,
                "client": bool(getattr(cls, "_rw_client", False)),
                "props": {name: preview(getattr(comp, name, None)) for name in cls._rw_props},
                "state": state_of(comp),
                "handlers": sorted(
                    f"{handlers[hid]['event']}: {handlers[hid]['method']}"
                    for hid in runtime.component_handlers.get(cid, ())
                    if hid in handlers
                ),
            }
        )
    names = {c["id"]: c["name"] for c in components}
    return {
        "page": runtime.id,
        "revision": runtime.revision,
        "path": runtime.context.request.url.path if runtime.context.request is not None else None,
        "components": components,
        "handlers": {
            hid: f"{names.get(h['component'], '?')}.{h['method']}" for hid, h in handlers.items() if h["component"]
        },
    }
