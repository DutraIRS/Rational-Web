"""Layouts that every mail client shows: Gmail drops ``flex-direction``, ``gap`` and ``padding-inline``.

A column becomes blocks below each other, a row a table with one line, and logical paddings and margins become
physical ones. Used by :func:`rational.mail.render_email`, on styles that are resolved already.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from .rendering.nodes import Node, TextNode

# A declaration ends at a semicolon, but not at one inside quotes or parentheses (``url(data:image/png;base64,...)``).
_DECLARATION = re.compile(r"""(?:"[^"]*"|'[^']*'|\([^)]*\)|[^;"'(])+""")
_SIDES = {"inline": ("left", "right"), "block": ("top", "bottom")}
_FLEX_ONLY = ("flex-direction", "flex-wrap", "justify-content", "align-items", "gap", "row-gap", "column-gap")
_TEXT_ALIGN = {"center": "center", "end": "right", "flex-end": "right"}
_VERTICAL = {"center": "middle", "end": "bottom", "flex-end": "bottom", "baseline": "baseline"}


def _parse(css: str) -> dict[str, str]:
    found = (text.partition(":") for text in _DECLARATION.findall(css))
    return {name.strip(): value.strip() for name, _, value in found if value.strip()}


def _write(style: dict[str, str]) -> str:
    return "".join(f"{name}:{value};" for name, value in style.items())


def _physical(style: dict[str, str]) -> dict[str, str]:
    """``padding-inline:8px`` as ``padding-left:8px;padding-right:8px``."""
    out: dict[str, str] = {}
    for name, value in style.items():
        kind, _, axis = name.partition("-")
        if kind in ("padding", "margin") and axis in _SIDES and "(" not in value:
            start, *end = value.split()
            first, last = _SIDES[axis]
            out[f"{kind}-{first}"], out[f"{kind}-{last}"] = start, end[0] if end else start
        else:
            out[name] = value
    return out


def _box(tag: str, css: str, *children: Any, **attrs: str) -> Node:
    return Node(tag, (*attrs.items(), *((("style", css),) if css else ())), children)


def _items(node: Node) -> list[Any]:
    return [c for c in node.children if not (isinstance(c, TextNode) and not c.text.strip())]


def for_mail(node: Node) -> Node:
    """``node``, whose children are done already, with a layout that needs no flexbox."""
    before = str(node.attr("style") or "")
    if not before:
        return node
    style = _physical(_parse(before))
    children: tuple[Any, ...] = node.children
    if style.get("display") in ("flex", "inline-flex"):
        style, children = _without_flex(node, style)
    attrs = [(name, value) for name, value in node.attrs if name != "style"]
    if style:
        attrs.append(("style", _write(style)))
    return replace(node, attrs=tuple(attrs), children=children)


def _without_flex(node: Node, style: dict[str, str]) -> tuple[dict[str, str], tuple[Any, ...]]:
    flex = {name: style.pop(name) for name in _FLEX_ONLY if name in style}
    gaps = flex.get("gap", "0").split()
    below, beside = flex.get("row-gap", gaps[0]), flex.get("column-gap", gaps[-1])
    align, justify = flex.get("align-items", ""), flex.get("justify-content", "")
    items = _items(node)
    if style.pop("display") == "inline-flex" or node.tag in ("a", "button", "span", "label"):
        return {"display": "inline-block", **style}, node.children  # a button, a badge: its text is all there is
    if flex.get("flex-direction", "row").startswith("column"):
        if align in _TEXT_ALIGN:
            style.setdefault("text-align", _TEXT_ALIGN[align])
        return style, tuple(_below(node.tag, item, below if i else "0") for i, item in enumerate(items))
    if node.tag in ("ul", "ol", "tr", "table"):
        return style, node.children  # it may only hold its own kind of children: a list stays a list
    if flex.get("flex-wrap") == "wrap" and justify != "space-between":
        if justify in _TEXT_ALIGN:
            style.setdefault("text-align", _TEXT_ALIGN[justify])
        css = f"display:inline-block;vertical-align:{_VERTICAL.get(align, 'top')};margin:0 {beside} {below} 0;"
        return style, tuple(_box("div", css, item) for item in items)
    return style, (_row(items, beside, align, justify),)


def _below(parent: str, item: Any, gap: str) -> Any:
    """An item of a column. In a block of its own, because a link or a text would else stand beside the next one."""
    css = "" if gap == "0" else f"margin-top:{gap};"
    if parent not in ("ul", "ol"):
        return _box("div", css, item)
    if not css or not isinstance(item, Node):
        return item
    style = {**_parse(str(item.attr("style") or "")), "margin-top": gap}
    return replace(item, attrs=(*(a for a in item.attrs if a[0] != "style"), ("style", _write(style))))


def _row(items: list[Any], gap: str, align: str, justify: str) -> Node:
    cells = []
    fills = justify == "space-between"
    for i, item in enumerate(items):
        css = "padding:0;" if not i or gap == "0" else f"padding:0 0 0 {gap};"
        css += f"vertical-align:{_VERTICAL.get(align, 'top')};"
        own = _parse(str(item.attr("style") or "")) if isinstance(item, Node) else {}
        if own.get("flex-grow", "0") != "0":
            css, fills = css + "width:100%;", True
        elif justify == "space-between" and i and i == len(items) - 1:
            css += "text-align:right;"
        cells.append(_box("td", css, item))
    attrs = {"role": "presentation", "cellpadding": "0", "cellspacing": "0", "border": "0"}
    if justify in _TEXT_ALIGN and not fills:
        attrs["align"] = _TEXT_ALIGN[justify]
    return _box("table", "width:100%;" if fills else "", _box("tr", "", *cells), **attrs)
