"""What a form offered to choose from: a submitted value that was not among it is refused.

``Select``, ``RadioGroup``, ``CheckboxGroup`` and ``Combobox`` mark their element with :data:`CHOICES`. When a
form arrives, its handler runs only if each of them sent something that the page showed, in the tree the
browser was last sent. So nothing is kept while a page is drawn, and options that a component inside the form
drew again count as they are now.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .errors import FieldError
from .messages import Message
from .rendering.nodes import Node, TextNode

CHOICES = "data-rw-choices"
_CONTROLS = frozenset({"input", "select", "textarea", "button"})


def check_choices(form: Node, sent: dict[str, Any]) -> None:
    """Raise ``FieldError`` for the fields of ``form`` that sent a value their control did not offer."""
    offered: dict[str, set[str]] = {}
    free: set[str] = set()  # names that another control shares: it may send anything
    _gather(form, offered, free)
    refused: dict[str, str] = {}
    for name, values in offered.items():
        if name in free or name not in sent:
            continue
        value = sent[name]
        if any(str(item) not in values for item in (value if isinstance(value, list) else [value])):
            refused[name] = Message("rw.choice.not_listed")
    if refused:
        raise FieldError(refused)


def find_form(root: Node, handler_id: str) -> Node | None:
    """The form below ``root`` whose submit has the handler ``handler_id``."""
    return next((node for node in _nodes(root) if node.attr("data-rw-on-submit") == handler_id), None)


def _nodes(node: Node) -> Iterator[Node]:
    """``node`` and every element below it, except what a client component draws: that is the browser's."""
    if node.tag == "rw-island":
        return
    yield node
    for child in node.children:
        if isinstance(child, Node):
            yield from _nodes(child)


def _gather(node: Node, offered: dict[str, set[str]], free: set[str]) -> None:
    for child in node.children:
        if not isinstance(child, Node) or child.tag == "rw-island":
            continue
        if child.attr(CHOICES):
            for name, value in _options(child):
                offered.setdefault(name, set()).add(value)
            continue
        if child.tag in _CONTROLS and child.attr("name"):
            free.add(str(child.attr("name")))
        _gather(child, offered, free)


def _options(control: Node) -> Iterator[tuple[str, str]]:
    """The field name of a marked control with each value it offers."""
    nodes = list(_nodes(control))
    combobox = control.attr("data-rw-combobox")
    names = {str(node.attr("name")) for node in nodes if node.tag in _CONTROLS and node.attr("name")}
    for node in nodes:
        value: Any
        if node.tag == "option":
            value = node.attr("value")
        elif node.tag == "li":
            value = node.attr("data-value")
        elif node.tag == "input" and node.attr("name"):  # a button of a group, or the choice a combobox starts with
            value = node.attr("value")
            if combobox and not value:
                continue
        else:
            continue
        for name in names:
            yield name, _text(node) if value is None else str(value)
    if combobox and not any(node.attr("required") for node in nodes):
        for name in names:
            yield name, ""  # an empty box clears the choice


def _text(node: Node) -> str:
    return "".join(child.text for child in node.children if isinstance(child, TextNode))
