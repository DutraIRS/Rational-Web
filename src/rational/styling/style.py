"""``Style``: an immutable, typed bundle of CSS declarations.

``None`` means "unspecified" (never CSS ``none``). ``a | b`` merges right-biased:
every property set in ``b`` wins; nested pseudo-state and responsive styles are
merged recursively.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, TypeAlias

Length: TypeAlias = int | float | str
Color: TypeAlias = str

UNSAFE_VALUE = re.compile(r"[;{}<>]|/\*")
_NESTING = re.compile(r"[\"'()\[\]\\]")
RAW_PROPERTY = re.compile(r"^-{0,2}[a-zA-Z][a-zA-Z0-9-]*$")


class StyleError(ValueError):
    """An invalid or unsafe style value."""


def check_value(name: str, value: str) -> None:
    """Raise ``StyleError`` for a CSS value that could reach out of its declaration.

    That is one that ends it (``;``, a brace) or that swallows what follows: a page's rules share one style
    sheet, so an open quote or bracket would switch off every rule after it.
    """
    if UNSAFE_VALUE.search(value) or (_NESTING.search(value) and not _is_closed(value)):
        raise StyleError(f"unsafe characters in {name}={value!r}")


def _is_closed(value: str) -> bool:
    """Whether every quote and bracket that ``value`` opens is closed in it, and it does not end in a backslash."""
    closers: list[str] = []
    quote = ""
    chars = iter(value)
    for char in chars:
        if char == "\\":
            if next(chars, None) is None:
                return False
        elif quote:
            if char in "\n\r\f":
                return False
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char in "([":
            closers.append(")" if char == "(" else "]")
        elif char in ")]" and (not closers or closers.pop() != char):
            return False
    return not quote and not closers


PSEUDO_FIELDS = ("hover", "focus", "focus_visible", "active", "disabled", "placeholder")
MAPPING_FIELDS = ("viewport", "container", "raw")

# what each of these sets too: in ``a | b``, one that ``b`` has replaces them in ``a``
SHORTHANDS = {
    "layout": ("display", "direction"),
    "gap": ("row_gap", "column_gap"),
    "inset": ("top", "right", "bottom", "left"),
    "overflow": ("overflow_x", "overflow_y"),
    "border": tuple(f"border_{part}" for part in ("top", "right", "bottom", "left", "color", "width", "style")),
}
for _box in ("padding", "margin"):
    SHORTHANDS[_box] = tuple(f"{_box}_{part}" for part in ("x", "y", "top", "right", "bottom", "left"))
    SHORTHANDS[f"{_box}_x"] = (f"{_box}_left", f"{_box}_right")
    SHORTHANDS[f"{_box}_y"] = (f"{_box}_top", f"{_box}_bottom")


@dataclass(frozen=True, eq=True, repr=False)
class Style:
    """An immutable bundle of CSS declarations. ``None`` leaves a property unspecified; in ``a | b``, ``b`` wins."""

    # layout
    display: str | None = None
    layout: Literal["vertical", "horizontal"] | None = None
    direction: str | None = None
    wrap: bool | str | None = None
    justify: str | None = None
    align: str | None = None
    align_self: str | None = None
    gap: Length | None = None
    row_gap: Length | None = None
    column_gap: Length | None = None
    grow: int | float | None = None
    shrink: int | float | None = None
    basis: Length | None = None
    columns: int | str | None = None
    rows: int | str | None = None
    column_span: int | str | None = None
    position: str | None = None
    top: Length | None = None
    right: Length | None = None
    bottom: Length | None = None
    left: Length | None = None
    inset: Length | None = None
    z_index: int | None = None
    overflow: str | None = None
    overflow_x: str | None = None
    overflow_y: str | None = None
    # spacing
    padding: Length | None = None
    padding_x: Length | None = None
    padding_y: Length | None = None
    padding_top: Length | None = None
    padding_right: Length | None = None
    padding_bottom: Length | None = None
    padding_left: Length | None = None
    margin: Length | None = None
    margin_x: Length | None = None
    margin_y: Length | None = None
    margin_top: Length | None = None
    margin_right: Length | None = None
    margin_bottom: Length | None = None
    margin_left: Length | None = None
    # sizing
    width: Length | None = None
    height: Length | None = None
    min_width: Length | None = None
    max_width: Length | None = None
    min_height: Length | None = None
    max_height: Length | None = None
    aspect_ratio: str | float | None = None
    # typography
    font_family: str | None = None
    font_size: Length | None = None
    font_weight: int | str | None = None
    line_height: float | str | None = None
    letter_spacing: Length | None = None
    text_align: str | None = None
    text_transform: str | None = None
    text_decoration: str | None = None
    white_space: str | None = None
    vertical_align: str | None = None
    overflow_wrap: str | None = None
    word_break: str | None = None
    line_clamp: int | None = None
    color: Color | None = None
    # surface
    background: Color | None = None
    border: bool | str | None = None
    border_top: bool | str | None = None
    border_right: bool | str | None = None
    border_bottom: bool | str | None = None
    border_left: bool | str | None = None
    border_color: Color | None = None
    border_width: Length | None = None
    border_style: str | None = None
    border_radius: Length | None = None
    border_collapse: bool | str | None = None
    outline: str | None = None
    shadow: str | None = None
    opacity: float | None = None
    # behavior
    cursor: str | None = None
    transition: bool | str | None = None
    transform: str | None = None
    filter: str | None = None
    pointer_events: str | None = None
    user_select: str | None = None
    list_style: str | None = None
    object_fit: str | None = None
    container_type: str | None = None
    container_name: str | None = None
    # nested
    hover: Style | None = None
    focus: Style | None = None
    focus_visible: Style | None = None
    active: Style | None = None
    disabled: Style | None = None
    placeholder: Style | None = None
    viewport: Mapping[str, Style] | None = None
    container: Mapping[str, Style] | None = None
    raw: Mapping[str, str] | None = None

    _items: tuple[tuple[str, Any], ...] = field(init=False, repr=False, compare=False)
    _key: tuple[Any, ...] = field(init=False, repr=False, compare=False)
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        # One pass: validate eagerly (so errors point at the line that built the style),
        # freeze mappings, and cache the set fields and the value key. Styles are immutable,
        # so hashing, equality and compiler cache lookups never walk all fields again.
        items: list[tuple[str, Any]] = []
        for name, value in self.__dict__.items():
            if value is None:
                continue
            if name == "line_clamp" and (isinstance(value, bool) or not isinstance(value, int)):
                raise StyleError(f"line_clamp must be a number of lines, not {value!r}")
            if isinstance(value, str):
                check_value(name, value)
            if name in MAPPING_FIELDS:
                frozen = MappingProxyType(dict(value))
                object.__setattr__(self, name, frozen)
                items.append((name, frozen))
            else:
                items.append((name, value))
        for prop, raw_value in (self.raw or {}).items():
            if not RAW_PROPERTY.match(prop):
                raise StyleError(f"invalid raw CSS property {prop!r}")
            check_value(f"raw[{prop!r}]", str(raw_value))
        key = tuple((name, _key_of(value)) for name, value in items)
        object.__setattr__(self, "_items", tuple(items))
        object.__setattr__(self, "_key", key)
        object.__setattr__(self, "_hash", hash(key))

    def __or__(self, other: Style | None) -> Style:
        if other is None:
            return self
        if not isinstance(other, Style):
            return NotImplemented
        cache_key = (self._key, other._key)
        cached = _MERGE_CACHE.get(cache_key)
        if cached is not None:
            return cached
        replaced = {part for name, _ in other._items for part in SHORTHANDS.get(name, ())}
        merged = {name: value for name, value in self._items if name not in replaced}
        for name, b in other._items:
            a = merged.get(name)
            if a is None:
                merged[name] = b
            elif name in PSEUDO_FIELDS:
                merged[name] = a | b
            elif name in ("viewport", "container"):
                merged[name] = {k: (a[k] | b[k]) if k in a and k in b else b.get(k, a.get(k)) for k in {**a, **b}}
            elif name == "raw":
                merged[name] = {**a, **b}
            else:
                merged[name] = b
        result = Style(**merged)
        if len(_MERGE_CACHE) >= _MERGE_CACHE_SIZE:
            _MERGE_CACHE.clear()
        _MERGE_CACHE[cache_key] = result
        return result

    def __ror__(self, other: Style | None) -> Style:
        if other is None:
            return self
        return NotImplemented

    def items(self) -> tuple[tuple[str, Any], ...]:
        """The set (non-``None``) fields, in declaration order."""
        return self._items

    def key(self) -> tuple[Any, ...]:
        """A hashable value identity: equal styles have equal keys."""
        return self._key

    def __hash__(self) -> int:
        return self._hash

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Style) and self._key == other._key

    def __repr__(self) -> str:
        values = ((k, dict(v) if k in MAPPING_FIELDS else v) for k, v in self._items)  # Python code, not mappingproxy()
        return "Style(" + ", ".join(f"{k}={v!r}" for k, v in values) + ")"

    def __bool__(self) -> bool:
        return bool(self._items)


_MERGE_CACHE: dict[tuple[Any, Any], Style] = {}
_MERGE_CACHE_SIZE = 4096


def _key_of(value: Any) -> Any:
    if isinstance(value, Style):
        return value._key
    if isinstance(value, Mapping):
        return tuple(sorted((k, _key_of(v)) for k, v in value.items()))
    return value


def merge(*styles: Style | None) -> Style | None:
    """Merge styles from left to right, later ones winning. ``None`` items are skipped; ``None`` if nothing is left."""
    out: Style | None = None
    for s in styles:
        if s is not None:
            out = s if out is None else out | s
    return out
