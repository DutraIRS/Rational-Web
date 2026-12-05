"""Type annotations, each resolved on its own.

``typing.get_type_hints`` evaluates every annotation of a class or function at once, so one name that
exists only for type checkers (imported under ``if TYPE_CHECKING:``) makes it fail for all of them. The
framework validates input against annotations: path parameters, event payloads, remote arguments and
socket messages. So it resolves only the annotations it needs, and when one of those cannot be resolved
it fails where the input is declared, never by leaving the input unvalidated.
"""

from __future__ import annotations

import inspect
import sys
import typing
from collections.abc import Iterable
from typing import Any

FIX = "import it at run time, not only under `if TYPE_CHECKING:`"


def own_annotations(obj: Any) -> dict[str, Any]:
    """The annotations ``obj`` declares itself (for a class, not its bases'), without evaluating them.

    Each is a string unless it was evaluated when it was declared. Lazy annotations (Python 3.14) come back
    as their source text.
    """
    if sys.version_info >= (3, 14):
        import annotationlib

        try:
            return dict(annotationlib.get_annotations(obj, format=annotationlib.Format.STRING))
        except TypeError:  # nothing that holds annotations
            return {}
    if isinstance(obj, type):
        return dict(obj.__dict__.get("__annotations__", {}))
    return dict(getattr(obj, "__annotations__", None) or {})


def annotations_of(
    obj: Any, names: Iterable[str], *, owner: str, kind: str = "parameter", default: Any = Any
) -> dict[str, Any]:
    """The annotation of each of ``names`` on ``obj``, ``Annotated`` metadata included.

    ``obj`` is a class (its attributes, its bases' too) or a function (its parameters, and ``"return"`` for
    its result). A name without an annotation gets ``default``.

    Raises:
        TypeError: one of ``names`` has an annotation that cannot be resolved. The message names
            ``owner`` and the ``kind`` of thing it annotates.
    """
    names = list(names)
    try:
        hints = typing.get_type_hints(obj, include_extras=True)
    except Exception:  # one of its annotations cannot be resolved; maybe not one of these
        hints = {}
        for name in names:
            try:
                hints[name] = _resolve(obj, name)
            except KeyError:
                continue  # not annotated
            except Exception as e:
                where = f"{owner}: its return type" if name == "return" else f"{owner}.{name}: the type of this {kind}"
                raise TypeError(f"{where} cannot be resolved ({e}); {FIX}") from e
    return {name: hints.get(name, default) for name in names}


def _resolve(obj: Any, name: str) -> Any:
    """The annotation of ``name`` on ``obj``, evaluated on its own. ``KeyError`` if there is none."""
    if isinstance(obj, type):
        for klass in obj.__mro__:
            raw = own_annotations(klass)
            if name in raw:
                module = sys.modules.get(klass.__module__)
                return _evaluate(raw[name], getattr(module, "__dict__", {}), dict(vars(klass)))
        raise KeyError(name)
    return _evaluate(own_annotations(obj)[name], getattr(inspect.unwrap(obj), "__globals__", {}), None)


def _evaluate(raw: Any, globalns: dict[str, Any], localns: dict[str, Any] | None) -> Any:
    if not isinstance(raw, str):
        return raw
    alone = type("Alone", (), {"__annotations__": {"value": raw}})
    return typing.get_type_hints(alone, globalns=globalns, localns=localns, include_extras=True)["value"]
