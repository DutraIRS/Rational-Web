"""Immutable intermediate representation of rendered markup.

A tree built by components is *unresolved*: elements may still carry a
``Style`` and event bindings, and may contain ``Component`` instances as
children. The renderer turns it into a *resolved* tree in which styles are
class names, events are ``data-rw-*`` attributes and components are expanded.
Only resolved trees are serialized.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeAlias

if TYPE_CHECKING:
    from ..events import ClientOp
    from ..styling.style import Style

AttrValue: TypeAlias = str | int | float | bool | None

EVENT_NAMES = frozenset(
    {"click", "input", "change", "submit", "keydown", "enter", "blur", "upload"}
    | {"keyup", "focus", "hover", "scroll"}
    | {"pointerdown", "pointerup", "pointermove", "pointercancel", "pointerenter", "pointerleave"}
    | {"touchstart", "touchmove", "touchend", "touchcancel"}
    | {"dragstart", "dragover", "drop", "dragend"}
    | {"passkey"}  # rational.passkeys: the browser's answer to a passkey button
    | {"subscribe"}  # rational.notifications: the browser's push subscription
)
# The ones a browser fires dozens of times a second: it sends them at most every so often (``@throttle``).
HIGH_FREQUENCY_EVENTS = frozenset({"pointermove", "scroll", "touchmove", "dragover"})

_TAG_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9-]*$")
_ATTR_RE = re.compile(r"^[a-zA-Z_:][-a-zA-Z0-9_:.]*$")
_FORBIDDEN_TAGS = frozenset({"script", "style"})
_FORBIDDEN_ATTRS = frozenset({"srcdoc"})
_URL_ATTRS = frozenset({"href", "src", "action", "formaction", "poster", "cite", "data", "xlink:href"})
_UNSAFE_SCHEMES = ("javascript:", "vbscript:", "data:")
_CONTROL_RE = re.compile(r"[\x00-\x20\x7f]+")


class UnsafeMarkupError(ValueError):
    """Raised when markup would allow script injection."""


@dataclass(frozen=True, slots=True)
class TextNode:
    """A piece of text in a tree. It is escaped when rendered."""

    text: str


@dataclass(frozen=True, slots=True)
class RawHTML:
    """Pre-built markup that bypasses escaping. Create it only via ``unsafe_html``."""

    html: str


@dataclass(frozen=True, slots=True)
class Node:
    """An HTML element in a tree: tag, attributes, children and key, plus the style and events the renderer resolves."""

    tag: str
    attrs: tuple[tuple[str, AttrValue], ...] = ()
    children: tuple[Any, ...] = ()
    key: str | None = None
    style: Style | None = None
    events: tuple[tuple[str, Callable[..., Any]], ...] = ()
    client: tuple[tuple[str, tuple[ClientOp, ...]], ...] = field(default=())

    def __post_init__(self) -> None:
        validate_tag(self.tag)
        for name, value in self.attrs:
            validate_attr(name, value)

    def attr(self, name: str) -> AttrValue:
        """The value of the attribute ``name``, or ``None`` if it is not set."""
        for n, v in self.attrs:
            if n == name:
                return v
        return None


def unsafe_html(html: str) -> RawHTML:
    """Insert ``html`` verbatim. The caller is responsible for sanitizing it."""
    return RawHTML(html)


@functools.lru_cache(maxsize=512)
def validate_tag(tag: str) -> None:
    """Raises ``UnsafeMarkupError`` for a tag name that is invalid or forbidden (``script`` and ``style``)."""
    # Cached: an app uses a small set of tag names, and only valid ones get cached (errors raise).
    if not _TAG_RE.match(tag):
        raise UnsafeMarkupError(f"invalid tag name {tag!r}")
    if tag.lower() in _FORBIDDEN_TAGS:
        raise UnsafeMarkupError(f"<{tag}> elements are not allowed; use unsafe_html() deliberately")


def validate_attr(name: str, value: AttrValue) -> None:
    """Reject attribute names and values that could run script (``on*``, ``srcdoc``, ``javascript:`` URLs)."""
    if _is_url_attr(name) and value is not None and not isinstance(value, bool):
        check_url(str(value))  # what will be written: a pydantic AnyUrl may hold javascript: too


@functools.lru_cache(maxsize=1024)
def _is_url_attr(name: str) -> bool:
    """Validate an attribute *name* (cached) and report whether its value is a URL."""
    if not _ATTR_RE.match(name):
        raise UnsafeMarkupError(f"invalid attribute name {name!r}")
    lowered = name.lower()
    if lowered.startswith("on"):
        raise UnsafeMarkupError(f"inline handler attribute {name!r} is not allowed; pass on_<event>=handler instead")
    if lowered in _FORBIDDEN_ATTRS:
        raise UnsafeMarkupError(f"attribute {name!r} can carry script; use unsafe_html() deliberately")
    return lowered in _URL_ATTRS


def is_url_attribute(name: str) -> bool:
    """True if attribute ``name`` holds a URL (``href``, ``src``...). Raises for names that are never allowed."""
    return _is_url_attr(name)


def with_base(url: str, base: str) -> str:
    """``url`` under the app's root path (``base``, ``"/my-repo"``) if it is root-relative (``/about``).

    Other URLs (absolute, ``//host``, relative, ``#top``) and ones that already start with ``base`` stay as
    they are. ``base`` may also be a relative way back to the site root (``".."``) for exported pages.
    """
    if not base or not url.startswith("/") or url.startswith(("//", base + "/")) or url == base:
        return url
    return base + url


def check_url(value: str) -> None:
    """Raises ``UnsafeMarkupError`` for a URL with an unsafe scheme such as ``javascript:``.

    ``data:`` URLs of images other than SVG are allowed.
    """
    normalized = _CONTROL_RE.sub("", value).lower()
    if normalized.startswith("data:image/") and not normalized.startswith("data:image/svg"):
        return
    if normalized.startswith(_UNSAFE_SCHEMES):
        raise UnsafeMarkupError(f"unsafe URL scheme in {value[:40]!r}")


def flatten(items: Iterable[Any]) -> list[Any]:
    """Flatten nested lists/tuples and drop ``None``/``False``; numbers become strings."""
    out: list[Any] = []
    for item in items:
        if isinstance(item, (str, Node, TextNode)):  # nearly all of them: the test for an Iterator is a slow one
            out.append(item)
        elif item is None or item is False or item is True:
            continue
        elif isinstance(item, (int, float)):
            out.append(str(item))
        elif isinstance(item, (list, tuple, Iterator)):
            out.extend(flatten(item))
        else:
            out.append(item)
    return out
