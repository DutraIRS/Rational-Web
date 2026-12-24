"""Accessible form controls.

Every control has a visible (or screen-reader-only) ``<label>``, a stable id,
and an error slot wired through ``aria-describedby`` that the browser runtime
fills when a submit handler's payload fails validation.

The id comes from the field's ``name`` (``dom_id``); pass ``id=`` to replace it
when the same field name appears twice on a page (a search box in the header and
one in a filters sidebar, a sign-in form on the page and in a dialog): the
``-help`` and ``-error`` ids follow the id you pass, so no two elements share one.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from .._tracking import dom_id
from ..choices import CHOICES
from ..filetypes import TypeRules, UploadRule
from ..messages import Message, render_text
from ..rendering.builder import EventValue, h
from ..rendering.nodes import Node
from ..styling.style import Style, merge
from ._handlers import each_handler, many_of, one_of

if TYPE_CHECKING:
    from ..state import Binding

FORM = Style(layout="vertical", gap="md")
FIELD = Style(layout="vertical", gap=6, min_width=0)
LABEL = Style(font_size="sm", font_weight=600)
HELP = Style(font_size="sm", color="muted")
ERROR = Style(font_size="sm", color="danger")
CONTROL = Style(
    width="100%",
    padding_y=9,
    padding_x=12,
    border=True,
    border_radius="md",
    background="surface",
    color="on_surface",
    font_size="md",
    line_height=1.4,
    transition=True,
    focus=Style(border_color="primary"),  # the ring is the theme's :focus-visible outline, as everywhere
    placeholder=Style(color="muted"),
    disabled=Style(opacity=0.6, cursor="not-allowed"),
)
CHECK_ROW = Style(display="inline-flex", align="center", gap="sm", cursor="pointer")
CHECKBOX = Style(width=18, height=18, margin=0, raw={"accent-color": "var(--rw-color-primary)"})

_NAME_RE = re.compile(r"[^a-zA-Z0-9_]+")


def _bound(bind: Binding, handler: EventValue, event: str) -> tuple[Any, EventValue]:
    """The value to show and the handler to install for ``bind=``."""
    if handler is not None:
        raise TypeError(f"pass bind= or {event}=, not both")
    return bind.value, bind.set


def _name_from(label: str) -> str:
    return _NAME_RE.sub("_", label.strip().lower()).strip("_") or "field"


def Form(
    *children: Any,
    on_submit: EventValue = None,
    style: Style | None = None,
    key: str | int | None = None,
    **attrs: Any,
) -> Node:
    """A form whose submit sends all named fields to ``on_submit`` (no page reload).

    Annotate the handler parameter with a Pydantic model to validate the data.
    """
    return h("form", *children, on_submit=on_submit, key=key, style=merge(FORM, style), **attrs)


def _field(
    label: str,
    control_id: str,
    name: str,
    control: Node,
    *,
    help: str | None,
    error: str | None,
    hide_label: bool,
    style: Style | None,
    key: str | int | None,
    standalone: bool = False,
) -> Node:
    """``standalone``: the control is not in a ``<form>``, so the browser shows its errors in this wrapper."""
    label_node = h(
        "label",
        label,
        for_=control_id,
        class_="rw-sr-only" if hide_label else None,
        style=None if hide_label else LABEL,
    )
    return h(
        "div",
        label_node,
        control,
        *_messages(control_id, name, help, error),
        data_rw_field=True if standalone else None,
        key=key,
        style=merge(FIELD, style),
    )


def _messages(control_id: str, name: str, help: str | None, error: str | None) -> list[Node]:
    """The help text, if any, and the error slot that the runtime fills when validation fails."""
    slot = h(
        "p",
        error or "",
        id=f"{control_id}-error",
        hidden=not error,
        data_rw_error_for=name,
        aria_live="polite",
        style=ERROR,
    )
    return [h("p", help, id=f"{control_id}-help", style=HELP), slot] if help else [slot]


def _a11y(control_id: str, help: str | None, error: str | None) -> dict[str, str | None]:
    """ARIA wiring shared by every labelled control: invalid state + help/error descriptions."""
    described = [f"{control_id}-help"] if help else []
    return {
        "aria_invalid": "true" if error else None,
        "aria_describedby": " ".join([*described, f"{control_id}-error"]),
    }


def Input(
    label: str,
    *,
    name: str | None = None,
    id: str | None = None,
    value: str | float | None = None,
    type: str = "text",
    placeholder: str | None = None,
    required: bool = False,
    disabled: bool = False,
    autocomplete: str | None = None,
    help: str | None = None,
    error: str | None = None,
    hide_label: bool = False,
    on_input: EventValue = None,
    on_change: EventValue = None,
    on_enter: EventValue = None,
    bind: Binding | None = None,
    style: Style | None = None,
    key: str | int | None = None,
    **attrs: Any,
) -> Node:
    """A labelled text-like input. ``on_input`` handlers receive the value (debounced)."""
    if bind is not None:
        value, on_input = _bound(bind, on_input, "on_input")
    name = name or _name_from(label)
    control_id = id or dom_id(name)
    control = h(
        "input",
        id=control_id,
        name=name,
        type=type,
        value=value,
        placeholder=placeholder,
        required=required,
        disabled=disabled,
        autocomplete=autocomplete,
        **_a11y(control_id, help, error),
        on_input=on_input,
        on_change=on_change,
        on_enter=on_enter,
        style=CONTROL,
        **attrs,
    )
    return _field(label, control_id, name, control, help=help, error=error, hide_label=hide_label, style=style, key=key)


def Textarea(
    label: str,
    *,
    name: str | None = None,
    id: str | None = None,
    value: str | None = None,
    rows: int = 4,
    placeholder: str | None = None,
    required: bool = False,
    help: str | None = None,
    error: str | None = None,
    hide_label: bool = False,
    on_input: EventValue = None,
    on_change: EventValue = None,
    bind: Binding | None = None,
    style: Style | None = None,
    key: str | int | None = None,
    **attrs: Any,
) -> Node:
    """A labelled multi-line text field, with optional help and error text. ``bind`` ties it to a ``State``."""
    if bind is not None:
        value, on_input = _bound(bind, on_input, "on_input")
    name = name or _name_from(label)
    control_id = id or dom_id(name)
    control = h(
        "textarea",
        value or "",
        id=control_id,
        name=name,
        rows=rows,
        placeholder=placeholder,
        required=required,
        **_a11y(control_id, help, error),
        on_input=on_input,
        on_change=on_change,
        style=merge(CONTROL, Style(raw={"resize": "vertical"})),
        **attrs,
    )
    return _field(label, control_id, name, control, help=help, error=error, hide_label=hide_label, style=style, key=key)


def Select(
    label: str,
    options: Sequence[str | tuple[str, str]],
    *,
    name: str | None = None,
    id: str | None = None,
    value: str | None = None,
    required: bool = False,
    any_value: bool = False,
    help: str | None = None,
    error: str | None = None,
    hide_label: bool = False,
    on_change: EventValue = None,
    bind: Binding | None = None,
    style: Style | None = None,
    key: str | int | None = None,
    **attrs: Any,
) -> Node:
    """``options`` are values or ``(value, label)`` pairs.

    A value that is not one of them (a forged request) is refused with a field error, whether it comes to
    ``on_change``, to ``bind=`` or with the form around the control, and the handler does not run.
    ``any_value=True`` turns that off, for a control whose options a script of yours changes in the browser.
    """
    if bind is not None:
        value, on_change = _bound(bind, on_change, "on_change")
    name = name or _name_from(label)
    control_id = id or dom_id(name)
    option_nodes = []
    offered = set()
    for option in options:
        opt_value, opt_label = option if isinstance(option, tuple) else (option, option)
        option_nodes.append(h("option", opt_label, value=opt_value, selected=opt_value == value))
        offered.add(str(opt_value))
    if not any_value:
        attrs[CHOICES] = True
        only = many_of if attrs.get("multiple") else one_of
        on_change = each_handler(on_change, lambda fn: only(fn, name, offered, Message("rw.choice.not_listed")))
    control = h(
        "select",
        *option_nodes,
        id=control_id,
        name=name,
        required=required,
        **_a11y(control_id, help, error),
        on_change=on_change,
        style=CONTROL,
        **attrs,
    )
    return _field(
        label,
        control_id,
        name,
        control,
        help=help,
        error=error,
        hide_label=hide_label,
        style=style,
        key=key,
        standalone=True,
    )


def Checkbox(
    label: str,
    *,
    name: str | None = None,
    id: str | None = None,
    value: str = "true",
    checked: bool = False,
    disabled: bool = False,
    help: str | None = None,
    error: str | None = None,
    on_change: EventValue = None,
    bind: Binding | None = None,
    style: Style | None = None,
    key: str | int | None = None,
    **attrs: Any,
) -> Node:
    """``on_change`` handlers receive ``True``/``False``. ``value`` is what the form sends when it is ticked."""
    if bind is not None:
        checked, on_change = _bound(bind, on_change, "on_change")
    name = name or _name_from(label)
    control_id = id or dom_id(name)
    box = h(
        "input",
        type="checkbox",
        id=control_id,
        name=name,
        value=value,
        checked=checked,
        disabled=disabled,
        **_a11y(control_id, help, error),
        on_change=on_change,
        style=CHECKBOX,
        **attrs,
    )
    row = h("label", box, h("span", label), for_=control_id, style=CHECK_ROW)
    return h("div", row, *_messages(control_id, name, help, error), key=key, style=merge(FIELD, style))


UPLOADS = Style(layout="vertical", gap=4, list_style="none", margin=0, padding=0, font_size="sm")


def FileInput(
    label: str,
    *,
    on_upload: EventValue,
    name: str | None = None,
    id: str | None = None,
    accept: Sequence[str] | str | None = None,
    max_size: int | None = None,
    multiple: bool = False,
    required: bool = False,
    disabled: bool = False,
    help: str | None = None,
    error: str | None = None,
    hide_label: bool = False,
    style: Style | None = None,
    key: str | int | None = None,
    **attrs: Any,
) -> Node:
    """A labelled file input that uploads each chosen file at once, to the app's storage.

    ``on_upload`` receives an :class:`~rational.storage.UploadedFile` for each file, after the server has
    checked it and stored it; it is called once per file, so ``multiple=True`` needs nothing more. If the
    handler raises, the file is deleted again.

    ``accept``: the types the input takes, as in HTML (``"image/*"``, ``"application/pdf"``, ``".csv"``, or
    a list). ``max_size``: the most bytes one file may have (never more than ``Limits.max_upload_bytes``).
    The browser checks both before it sends a file, and the server checks them again against the file's
    first bytes: never rely on the browser's check.

    Each file gets a line under the input with its name and a progress bar, which ends with a check mark or
    with the reason it was refused. The same steps arrive as ``rw:upload`` events on the input, for your own
    display. Inside a ``Form``, an upload does not wait for the submit: keep the file's ``key`` in state and
    submit that.

    Raises:
        ValueError: ``accept`` is not a list of types or known extensions, or ``max_size`` is not positive.
        TypeError: ``on_upload`` is not a handler.
    """
    if not callable(on_upload) and not isinstance(on_upload, list):
        raise TypeError("FileInput needs on_upload=a handler that takes an UploadedFile")
    if max_size is not None and max_size < 1:
        raise ValueError("max_size must be a positive number of bytes")
    types = TypeRules.parse(accept)
    entries = [accept] if isinstance(accept, str) else list(accept or ())
    name = name or _name_from(label)
    control_id = id or dom_id(name)
    control = h(
        "input",
        id=control_id,
        name=name,
        type="file",
        accept=",".join(entries) or None,
        multiple=multiple,
        required=required,
        disabled=disabled,
        data_rw_upload=UploadRule(types, max_size).to_attr(),
        **_a11y(control_id, help, error),
        on_upload=on_upload,
        style=CONTROL,
        **attrs,
    )
    # The runtime fills this list in; a re-render must not wipe it. It carries the browser's own refusals, in
    # the visitor's language, for the runtime to fill in.
    progress = h(
        "ul",
        id=f"{control_id}-files",
        data_rw_upload_list=True,
        data_rw_ignore=True,
        data_rw_too_large=render_text("rw.upload.too_large", size="{size}"),
        data_rw_wrong_type=render_text("rw.upload.type_not_accepted", type="{type}"),
        aria_live="polite",
        style=UPLOADS,
    )
    # Standalone: an upload is not a submit, so the browser shows a handler's FieldError in this wrapper.
    node = _field(
        label,
        control_id,
        name,
        control,
        help=help,
        error=error,
        hide_label=hide_label,
        style=style,
        key=key,
        standalone=True,
    )
    return replace(node, children=(*node.children[:2], progress, *node.children[2:]))  # after label and control
