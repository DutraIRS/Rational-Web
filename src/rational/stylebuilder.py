"""The style builder of ``--dev``: the "Style" tab of the devtools panel (``static/stylebuilder.js``).

``GET /_rational/dev/style/form`` answers with the options of the form, made from the fields of ``Style`` and the
app's theme. ``GET /_rational/dev/style?class=rw-...&changes={...}`` answers with the style of that class with the
changes merged over it: its CSS, by the compiler that the app uses, and its Python code. Both exist in debug mode
only, and change nothing on the server.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import fields
from typing import Any

from .styling.compiler import StyleCompiler
from .styling.responsive import Breakpoint
from .styling.style import PSEUDO_FIELDS, Style
from .styling.theme import COLOR_TOKENS

CODE_WIDTH = 88  # characters: longer code goes on several lines
SIZE_FIELDS = ("viewport", "container")

# the form: title -> the options that are always in sight, and the ones behind "More"
_SIDES = ("top", "right", "bottom", "left")
GROUPS: Mapping[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "Space": (
        ("padding", "padding_x", "padding_y", "margin", "margin_x", "margin_y", "gap"),
        (*(f"padding_{s}" for s in _SIDES), *(f"margin_{s}" for s in _SIDES), "row_gap", "column_gap"),
    ),
    "Colour": (("color", "background", "opacity"), ()),
    "Text": (
        ("font_size", "font_weight", "text_align", "font_family"),
        (
            *("line_height", "letter_spacing", "text_transform", "text_decoration", "white_space", "line_clamp"),
            *("vertical_align", "overflow_wrap", "word_break", "list_style"),
        ),
    ),
    "Border and shadow": (
        ("border", "border_radius", "border_color", "border_width", "shadow"),
        ("border_style", *(f"border_{s}" for s in _SIDES), "border_collapse", "outline"),
    ),
    "Size": (
        ("width", "max_width", "height"),
        ("min_width", "min_height", "max_height", "aspect_ratio", "object_fit"),
    ),
    "Layout": (
        ("layout", "align", "justify", "wrap", "columns", "grow"),
        (
            *("display", "direction", "align_self", "shrink", "basis", "rows", "column_span"),
            *("container_type", "container_name"),
        ),
    ),
    "Position": (("position", *_SIDES, "z_index"), ("inset", "overflow", "overflow_x", "overflow_y")),
    "Behaviour": (("cursor", "transition"), ("transform", "filter", "pointer_events", "user_select")),
    "Any other CSS": (("raw",), ()),
}

_OVERFLOW = ("visible", "hidden", "auto", "scroll", "clip")
_ALIGN = ("start", "center", "end", "stretch", "baseline")
_WIDTHS = ("100%", "fit-content", "auto")
CHOICES: Mapping[str, Sequence[Any]] = {
    "align": _ALIGN,
    "align_self": _ALIGN,
    "aspect_ratio": ("1/1", "4/3", "16/9"),
    "border_style": ("solid", "dashed", "dotted", "double"),
    "column_span": (2, 3, 4),
    "columns": (1, 2, 3, 4),
    "container_type": ("inline-size", "normal"),
    "cursor": ("pointer", "default", "text", "grab", "not-allowed"),
    "direction": ("row", "column", "row-reverse", "column-reverse"),
    "display": ("block", "inline-block", "flex", "grid", "none"),
    "font_weight": (400, 500, 600, 700, 800),
    "grow": (0, 1),
    "height": _WIDTHS,
    "justify": ("start", "center", "end", "between", "around", "evenly"),
    "layout": ("vertical", "horizontal"),
    "line_clamp": (1, 2, 3),
    "line_height": (1, 1.25, 1.5, 1.75),
    "list_style": ("none", "disc", "decimal"),
    "max_width": (480, 640, 960, "100%", "60ch"),
    "object_fit": ("cover", "contain", "fill"),
    "overflow": _OVERFLOW,
    "overflow_wrap": ("anywhere", "break-word", "normal"),
    "overflow_x": _OVERFLOW,
    "overflow_y": _OVERFLOW,
    "pointer_events": ("none", "auto"),
    "position": ("relative", "absolute", "sticky", "fixed"),
    "shrink": (0, 1),
    "text_align": ("left", "center", "right", "justify"),
    "text_decoration": ("none", "underline", "line-through"),
    "text_transform": ("none", "uppercase", "lowercase", "capitalize"),
    "user_select": ("none", "text", "all"),
    "vertical_align": ("baseline", "top", "middle", "bottom"),
    "white_space": ("normal", "nowrap", "pre-wrap", "pre"),
    "width": _WIDTHS,
    "word_break": ("normal", "break-all", "keep-all"),
}
_TYPES = {f.name: str(f.type) for f in fields(Style) if f.init}


class OptionError(ValueError):
    """A change that ``Style`` or the compiler refuses; ``path`` says which one."""

    def __init__(self, path: Sequence[str], message: str) -> None:
        super().__init__(message)
        self.path = list(path)


def form(compiler: StyleCompiler) -> dict[str, Any]:
    """The groups of options, with their choices, and the conditions a part of a style can have, as JSON data."""
    return {
        "groups": [
            {
                "title": title,
                "main": [_option(compiler, name) for name in main],
                "more": [_option(compiler, name) for name in more],
            }
            for title, (main, more) in GROUPS.items()
        ],
        "states": list(PSEUDO_FIELDS),
        "viewport": {name: _widths(size) for name, size in compiler.breakpoints.items()},
        "container": {name: _widths(size) for name, size in compiler.containers.items()},
    }


def answer(compiler: StyleCompiler, class_name: str, changes: Mapping[str, Any], when: Sequence[str]) -> dict[str, Any]:
    """The style of ``class_name`` with ``changes`` over it, as JSON data for the panel.

    ``when`` is the condition the form is at, such as ``["hover"]`` or ``["viewport", "md"]``: the CSS shows that part
    as if the condition were met. Raises ``OptionError`` for a change that cannot be.
    """
    if when and when[0] not in (*PSEUDO_FIELDS, *SIZE_FIELDS):
        raise OptionError(when, f"{when[0]!r} is no condition of a style")
    changed = read(compiler, changes)
    base = (compiler.styles or {}).get(class_name)
    whole = base | changed if base is not None else changed
    met: Any = whole
    for step in when:
        met = getattr(met, step) if isinstance(met, Style) else (met or {}).get(step)
    compiled = compiler.compile(whole | met if when else whole)
    return {
        "known": base is not None,
        "style": plain(whole),
        "class": compiled.class_name,
        "rules": list(compiled.rules),
        "css": _changed_css(compiler, changed),
        "code": {"changes": code(changed), "whole": code(whole)},
    }


def read(compiler: StyleCompiler, data: Mapping[str, Any], path: Sequence[str] = ()) -> Style:
    """The ``Style`` that this JSON data describes. Raises ``OptionError`` for the first option that is wrong."""
    values: dict[str, Any] = {}
    for name, value in data.items():
        at = (*path, name)
        try:
            if name in PSEUDO_FIELDS:
                values[name] = read(compiler, value, at)
            elif name in SIZE_FIELDS:
                values[name] = {size: read(compiler, part, (*at, size)) for size, part in value.items()}
            elif name in _TYPES:
                values[name] = value
            else:
                raise OptionError(at, f"Style has no option {name!r}")
            compiler.compile(Style(**{name: values[name]}))
        except OptionError:
            raise
        except (TypeError, ValueError, AttributeError) as e:
            raise OptionError(at, str(e)) from None
    return Style(**values)


def plain(style: Style) -> dict[str, Any]:
    """The set fields as JSON data, in the form that ``read`` takes."""
    out: dict[str, Any] = {}
    for name, value in style.items():
        if isinstance(value, Style):
            out[name] = plain(value)
        elif isinstance(value, Mapping):
            out[name] = {key: plain(v) if isinstance(v, Style) else v for key, v in value.items()}
        else:
            out[name] = value
    return out


def code(value: Any, indent: str = "", beside: int = 0) -> str:
    """Python code for a ``Style``, or for a value in one, formatted as Ruff and Black do.

    ``beside`` is how many characters stand on the same line: a name before the value and a comma after it.
    """
    if isinstance(value, Style):
        start, end = "Style(", ")"
        parts = [(f"{name}=", v) for name, v in value.items()]
    elif isinstance(value, Mapping):
        start, end = "{", "}"
        parts = [(f"{code(key)}: ", v) for key, v in value.items()]
    elif isinstance(value, str):
        return repr(value) if '"' in value and "'" not in value else json.dumps(value, ensure_ascii=False)
    else:
        return repr(value)
    line = start + ", ".join(name + code(v) for name, v in parts) + end
    if len(indent) + beside + len(line) <= CODE_WIDTH and "\n" not in line:
        return line
    inner = indent + "    "
    lines = "".join(f"{inner}{name}{code(v, inner, len(name) + 1)},\n" for name, v in parts)
    return f"{start}\n{lines}{indent}{end}"


def _option(compiler: StyleCompiler, name: str) -> dict[str, Any]:
    kind = _TYPES[name]
    theme = compiler.theme
    if name == "raw":
        return {"name": name, "kind": "raw"}
    if "Color" in kind:
        colors = [*COLOR_TOKENS, *sorted(theme.color_names.difference(COLOR_TOKENS))]
        return {"name": name, "kind": "color", "css": name.replace("_", "-"), "choices": [{"value": c} for c in colors]}
    scales: dict[str, Mapping[str, str]] = {
        "font_size": theme.font_size,
        "font_family": theme.fonts,
        "border_radius": theme.radius,
        "shadow": theme.shadows,
    }
    scale = scales.get(name)
    if scale is None and name.startswith(("padding", "margin", "gap", "row_gap", "column_gap")):
        scale = theme.space
    choices: list[dict[str, Any]] = [{"value": key, "title": value} for key, value in (scale or {}).items()]
    if "bool" in kind:
        choices = [{"value": True, "label": "on"}, {"value": False, "label": "off"}]
    choices += [{"value": value} for value in CHOICES.get(name, ())]
    return {
        "name": name,
        "kind": "slider" if name == "opacity" else "value",
        "css": _css_name(compiler, name, choices[0]["value"] if choices else 1),
        "choices": choices,
        "number": any(word in kind for word in ("Length", "int", "float")),
        "free": "Literal" not in kind,  # other values than the choices
    }


def _css_name(compiler: StyleCompiler, name: str, value: Any) -> str | None:
    """The CSS property that an option sets, or ``None`` if it sets several."""
    properties = [part.partition(":")[0] for part in compiler.declarations(Style(**{name: value})).split(";") if part]
    return properties[0] if len(properties) == 1 else None


def _changed_css(compiler: StyleCompiler, style: Style, path: Sequence[str] = ()) -> list[list[Any]]:
    """What each option writes, as ``[path, property, value]``: the browser says which ones it does not understand."""
    out: list[list[Any]] = []
    for name, value in style.items():
        if isinstance(value, Style):
            out += _changed_css(compiler, value, (*path, name))
        elif name in SIZE_FIELDS:
            for size, part in value.items():
                out += _changed_css(compiler, part, (*path, name, size))
        else:
            for declaration in compiler.declarations(Style(**{name: value})).split(";"):
                prop, _, text = declaration.partition(":")
                if text:
                    out.append([[*path, name], prop, text])
    return out


def _widths(size: Breakpoint) -> str:
    if size.min is None:
        return f"below {size.max} px"
    return f"{size.min} px and up" if size.max is None else f"{size.min} to {size.max} px"
