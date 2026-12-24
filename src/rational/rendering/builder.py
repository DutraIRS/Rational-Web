"""``h()``: the low-level element builder every primitive is made from."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..events import ClientOp
from .nodes import EVENT_NAMES, AttrValue, Node, TextNode, flatten

if TYPE_CHECKING:
    from ..styling.style import Style

EventValue = Callable[..., Any] | ClientOp | list[Callable[..., Any] | ClientOp] | None


def attr_name(py_name: str) -> str:
    """``class_`` -> ``class``, ``aria_label`` -> ``aria-label``, ``data_x`` -> ``data-x``."""
    return py_name.rstrip("_").replace("_", "-")


def h(
    tag: str,
    *children: Any,
    key: str | int | None = None,
    style: Style | None = None,
    **kwargs: Any,
) -> Node:
    """Build an element.

    ``on_<event>=`` accepts a server handler, a ``js.*`` client operation or a
    list mixing both; an element that is ``disabled`` keeps no server handler. ``drag="id"`` lets
    the user drag the element (see ``on_dragstart``). ``ref=``
    takes a client component's ``Ref``, to reach the element from its code. Every other keyword is an
    HTML attribute (see ``attr_name``).
    """
    attrs: list[tuple[str, AttrValue]] = []
    events: list[tuple[str, Callable[..., Any]]] = []
    client: list[tuple[str, tuple[ClientOp, ...]]] = []
    for py_name, value in kwargs.items():
        if py_name.startswith("on_"):
            event = py_name[3:]
            if event not in EVENT_NAMES:
                raise ValueError(f"unsupported event {event!r}; expected one of {sorted(EVENT_NAMES)}")
            handlers, ops = split_event_value(value)
            events.extend((event, fn) for fn in handlers)
            if ops:
                client.append((event, tuple(ops)))
            continue
        if py_name == "drag":
            attrs.extend(drag_attrs(value, "tabindex" in kwargs))
            continue
        if py_name == "ref":
            attrs.append(("data-rw-ref", ref_name(value)))
            continue
        attrs.append((attr_name(py_name), value))
    if _is_disabled(kwargs.get("disabled")):
        events = []  # a browser fires none of them, so whoever sends one anyway forged it
    return Node(
        tag,
        attrs=tuple(attrs),
        children=tuple(normalize_children(children)),
        key=None if key is None else str(key),
        style=style,
        events=tuple(events),
        client=tuple(client),
    )


def _is_disabled(value: Any) -> bool:
    """Whether ``disabled=value`` disables the element. A value a client component computes is not known here."""
    return isinstance(value, (bool, int, str)) and value is not False


def ref_name(ref: Any) -> str:
    """The name ``ref=`` marks the element with (``data-rw-ref``).

    Raises ``TypeError`` unless ``ref`` is a client component's ``Ref``.
    """
    name = getattr(ref, "rw_ref_name", None)
    if not isinstance(name, str):
        raise TypeError(f"ref= takes a Ref() of a client component (ref=self.canvas), not {ref!r}")
    return name


def drag_attrs(item: AttrValue, has_tabindex: bool) -> list[tuple[str, AttrValue]]:
    """What ``drag=item`` means: the browser may drag the element, and so may the keyboard, so it is focusable.

    ``None`` (or ``False``) means this one cannot be dragged, so a list can pass ``drag=item.id if movable else None``.
    """
    if item is None or item is False:
        return []
    return [("data-rw-drag", item), ("draggable", "true"), *([] if has_tabindex else [("tabindex", 0)])]


def split_event_value(value: EventValue) -> tuple[list[Callable[..., Any]], list[ClientOp]]:
    """An event value as its server handler and its ``js.*`` operations.

    Raises ``TypeError`` for an item that is neither, and ``ValueError`` for more than one server handler.
    """
    items = value if isinstance(value, list) else [value]
    handlers: list[Callable[..., Any]] = []
    ops: list[ClientOp] = []
    for item in items:
        if item is None:
            continue
        if isinstance(item, ClientOp):
            ops.append(item)
        elif callable(item):
            handlers.append(item)
        else:
            raise TypeError(f"event handlers must be callables or js.* operations, got {item!r}")
    if len(handlers) > 1:
        raise ValueError("only one server handler per event; combine them in one method")
    return handlers, ops


def normalize_children(children: Any) -> list[Any]:
    """``children`` flattened into a list: text becomes ``TextNode``, and plain callables are called."""
    out: list[Any] = []
    for child in flatten(children):
        if isinstance(child, str):
            out.append(TextNode(child))
        elif isinstance(child, Node):
            out.append(child)
        elif callable(child) and not hasattr(child, "render"):
            out.extend(normalize_children([child()]))
        else:
            out.append(child)
    return out
