"""Turn an untrusted event payload into validated handler arguments.

A handler takes zero or one argument; its annotation decides the validation:
``Event`` (raw event), an ``EventData`` class such as ``Pointer`` (the event's typed payload), a Pydantic
model (form), any other type (the value), or no annotation (the raw value).
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, TypeAdapter, ValidationError

from .errors import InvalidInput
from .eventdata import DATA_FOR_EVENT, EventData
from .events import Event
from .messages import pydantic_message
from .typehints import annotations_of


class EventValidationError(InvalidInput):
    """An event's data failed validation; ``details`` lists each failing field and its message."""

    def __init__(self, exc: ValidationError) -> None:
        details = [
            {"field": ".".join(str(p) for p in err["loc"]), "message": _message(err)}
            for err in exc.errors(include_url=False)
        ]
        super().__init__(details=details)


def _message(err: Any) -> str:
    # Messages raised in custom validators come prefixed with "Value error, "; users don't need that.
    if err.get("type") == "value_error" and "error" in err.get("ctx", {}):
        return str(err["ctx"]["error"])  # the developer's own text: not Pydantic's to translate
    return pydantic_message(err)


@dataclass(frozen=True)
class _Shape:
    """What binding needs to know about a handler: inspecting one on every render would be slow."""

    problem: str | None = None  # why it cannot be a handler
    takes_payload: bool = False
    annotation: Any = Any


_shapes: dict[tuple[Any, ...], list[tuple[Any, _Shape]]] = {}
_SHAPES_PER_CODE = 64  # a factory can make one handler per model, each with its own payload type


def _shape(handler: Callable[..., Any]) -> _Shape:
    func = getattr(handler, "__func__", handler)
    code = getattr(func, "__code__", None)
    if code is None:
        return _inspect(handler, func)
    # By code object: lambdas recreated on every render share a shape. A decorator's wrappers all
    # have one code object too, so what they wrap counts as well. Functions made by one factory share
    # a code object but not always their annotations (the admin gives each model's handler its own
    # form), so the annotations pick the shape among those of the code object.
    unwrapped = inspect.unwrap(func)
    key = (code, getattr(unwrapped, "__code__", None), func is not handler)
    try:
        annotations = (dict(getattr(func, "__annotations__", None) or {}),
                       dict(getattr(unwrapped, "__annotations__", None) or {}))  # fmt: skip
    except Exception:  # noqa: BLE001 - an annotation that cannot be evaluated: _inspect says which
        return _inspect(handler, func)
    known = _shapes.setdefault(key, [])
    for seen, shape in known:
        if seen == annotations:
            return shape
    shape = _inspect(handler, func)
    if len(known) < _SHAPES_PER_CODE:
        known.append((annotations, shape))
    return shape


def _inspect(handler: Callable[..., Any], func: Callable[..., Any]) -> _Shape:
    """Defaulted positional parameters are the documented idiom for capturing values in lambdas
    (``lambda i=i: ...``), so only a required one receives the payload."""
    try:
        parameters = inspect.signature(handler).parameters.values()
    except (TypeError, ValueError):
        return _Shape()
    if any(p.kind is p.VAR_POSITIONAL for p in parameters):
        return _Shape("must not take *args")
    required = [
        p for p in parameters if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) and p.default is p.empty
    ]
    if len(required) > 1:
        return _Shape("must take at most one argument (the value/form/event)")
    if not required:
        return _Shape()
    name = required[0].name
    try:
        annotation = annotations_of(func, [name], owner=getattr(func, "__qualname__", repr(func)))[name]
    except TypeError as e:  # validated with the wrong type, or not at all, would be worse
        return _Shape(f"cannot validate its input: {e}")
    return _Shape(takes_payload=True, annotation=annotation)


def check_signature(handler: Callable[..., Any], event: str | None = None) -> None:
    """A handler takes at most one *required* positional parameter (the payload), and no ``*args``.

    With ``event``, a payload annotated with a class of ``rational.eventdata`` must be the one that event
    sends.

    Raises:
        TypeError: it takes more, the type of its payload cannot be resolved, or it asks for another
            event's payload.
    """
    shape = _checked(handler)
    annotation = shape.annotation
    if event is None or not (shape.takes_payload and _is_event_data(annotation)):
        return
    expected = DATA_FOR_EVENT.get(event)
    if expected is None or not (issubclass(annotation, expected) or issubclass(expected, annotation)):
        wanted = f"a {expected.__name__}" if expected else "no typed payload"
        raise TypeError(
            f"on_{event} handler {handler!r} asks for a {annotation.__name__}, but that event sends {wanted}"
        )


def _is_event_data(annotation: Any) -> bool:
    return isinstance(annotation, type) and issubclass(annotation, EventData)


def _checked(handler: Callable[..., Any]) -> _Shape:
    shape = _shape(handler)
    if shape.problem is not None:
        raise TypeError(f"event handler {handler!r} {shape.problem}")
    return shape


def bind_payload(handler: Callable[..., Any], event: str, payload: dict[str, Any]) -> list[Any]:
    """The arguments ``handler`` is called with for ``event``: none, or its payload validated by its annotation."""
    shape = _checked(handler)
    if not shape.takes_payload:
        return []
    annotation = shape.annotation
    if annotation is Event:
        return [_event(event, payload)]
    raw = payload.get("data") if _is_event_data(annotation) else _raw(event, payload)
    if annotation is Any:
        return [raw]
    if raw is None and isinstance(annotation, type) and issubclass(annotation, BaseModel):
        raw = {}
    try:
        return [_adapter(annotation).validate_python(raw)]
    except ValidationError as exc:
        raise EventValidationError(exc) from None


def _raw(event: str, payload: dict[str, Any]) -> Any:
    return payload.get("form") if event == "submit" else payload.get("value")


def _event(name: str, payload: dict[str, Any]) -> Event:
    """The generic event: dictionaries the browser sent, copied, so a handler cannot change the payload."""
    data = payload.get("data")
    return Event(
        name=name,
        value=payload.get("value"),
        key=payload.get("key"),
        form=dict(payload.get("form") or {}),
        data=dict(data) if isinstance(data, dict) else {},
    )


@functools.lru_cache(maxsize=1024)
def _adapter(annotation: Any) -> TypeAdapter[Any]:
    return TypeAdapter(annotation)
