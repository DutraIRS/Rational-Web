"""Controls that pick a value from a known set: radio group, date picker and combobox.

They are labelled, wired to help and error text, and bound to state exactly like ``Input`` and ``Select``.
The server checks every value against what they offered, whether it comes to their own handler, to ``bind=`` or
with the form around them. A ``DatePicker``'s limits, and a ``Combobox`` that takes other text or searches on the
server, are not checked in a form: say what is allowed in the model its handler takes.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Literal

from .._tracking import dom_id
from ..choices import CHOICES
from ..messages import Message
from ..rendering.builder import EventValue, h
from ..rendering.nodes import Node
from ..styling.style import Style, merge
from ._handlers import a_date, each_handler, many_of, one_of, text_of
from .forms import CHECK_ROW, CHECKBOX, CONTROL, FIELD, _a11y, _bound, _field, _messages, _name_from
from .layout import Grid

if TYPE_CHECKING:
    from ..state import Binding

Option = str | tuple[str, str]

FIELDSET = Style(border="0", padding=0, margin=0, min_width=0, display="flex", direction="column", gap=6)
LEGEND = Style(
    padding=0,
    margin=0,
    width="auto",
    font_size="sm",
    font_weight=600,
    line_height=1.4,
    raw={"float": "none"},  # Bootstrap's reboot floats a legend across the whole fieldset
)
RADIO_OPTIONS = {
    "vertical": Style(display="flex", direction="column", gap="sm"),
    "horizontal": Style(display="flex", direction="row", wrap=True, gap="md"),
}
RADIO = Style(width=18, height=18, margin=0, shrink=0, raw={"accent-color": "var(--rw-color-primary)"})
COMBOBOX = Style(position="relative")
LISTBOX = Style(
    position="absolute",
    top="100%",
    left=0,
    right=0,
    z_index=100,
    margin_top="xs",
    margin_bottom=0,
    margin_x=0,
    padding="xs",
    list_style="none",
    max_height="16rem",
    overflow_y="auto",
    background="surface",
    color="on_surface",
    border=True,
    border_radius="md",
    shadow="0 8px 24px rgba(0,0,0,.2)",
)
OPTION = Style(
    display="block",
    margin=0,
    padding_x="md",
    padding_y="sm",
    border_radius="sm",
    cursor="pointer",
    hover=Style(background="surface_alt"),
)

DEFAULT_MAX_OPTIONS = 100
DEFAULT_MAX_LENGTH = 200


def _choices(options: Sequence[Option]) -> list[tuple[str, str]]:
    """``options`` as ``(value, label)`` pairs, the first of each value only."""
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for option in options:
        value, label = option if isinstance(option, tuple) else (option, option)
        if value not in seen:
            seen.add(value)
            out.append((value, label))
    return out


def RadioGroup(
    label: str,
    options: Sequence[Option],
    *,
    name: str | None = None,
    value: str | None = None,
    direction: Literal["vertical", "horizontal"] = "vertical",
    required: bool = False,
    disabled: bool = False,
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
    """One choice out of a few, as native radio buttons in a ``fieldset`` with ``label`` as its legend.

    Follows the WAI-ARIA Authoring Practices *Radio Group* pattern, which the native elements already
    implement: Tab enters the group at the chosen option (or the first), the arrow keys move and choose,
    Space chooses the focused one. The ``fieldset`` has ``role="radiogroup"``, ``aria-required`` and
    ``aria-invalid``, and is described by the help and error text.

    ``options`` are values or ``(value, label)`` pairs, as for ``Select``. ``on_change`` receives the chosen
    value. A value that is not one of the options, from a forged request, is refused with a field error and
    the handler does not run; so is a form that sends one (``any_value=True`` turns the check off, as for
    ``Select``). A ``disabled`` group has no handler at all.

    Raises:
        ValueError: ``options`` is empty, or an option's value is empty or repeated.
    """
    if bind is not None:
        value, on_change = _bound(bind, on_change, "on_change")
    choices = _choices(options)
    if not choices or len(choices) != len(options) or any(not v for v, _ in choices):
        raise ValueError("RadioGroup needs at least one option, each with its own non-empty value")
    name = name or _name_from(label)
    control_id = dom_id(name)
    buttons = [
        h(
            "label",
            h(
                "input",
                type="radio",
                id=f"{control_id}-{i}",
                name=name,
                value=choice,
                checked=choice == value,
                required=required,
                disabled=disabled,
                style=RADIO,
            ),
            h("span", text),
            for_=f"{control_id}-{i}",
            style=merge(CHECK_ROW, Style(opacity=0.6, cursor="not-allowed") if disabled else None),
        )
        for i, (choice, text) in enumerate(choices)
    ]
    if disabled:
        on_change = None
    if not any_value:
        attrs[CHOICES] = True
        on_change = _one_of_options(on_change, name, choices)
    group = h(
        "fieldset",
        h("legend", label, class_="rw-sr-only" if hide_label else None, style=None if hide_label else LEGEND),
        h("div", *buttons, style=RADIO_OPTIONS[direction]),
        id=control_id,
        role="radiogroup",
        aria_required="true" if required else None,
        **_a11y(control_id, help, error),
        on_change=on_change,
        style=FIELDSET,
        **attrs,
    )
    return h(
        "div",
        group,
        *_messages(control_id, name, help, error),
        data_rw_field=True,
        key=key,
        style=merge(FIELD, style),
    )


def _one_of_options(handler: EventValue, name: str, choices: list[tuple[str, str]]) -> EventValue:
    allowed = {value for value, _ in choices}
    return each_handler(handler, lambda fn: one_of(fn, name, allowed, Message("rw.choice.not_listed")))


def CheckboxGroup(
    label: str,
    options: Sequence[Option],
    *,
    name: str | None = None,
    value: Sequence[str] = (),
    columns: int | None = None,
    direction: Literal["vertical", "horizontal"] = "vertical",
    required: bool = False,
    disabled: bool = False,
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
    """Any number of the options, as native checkboxes in a ``fieldset`` with ``label`` as its legend.

    ``options`` are values or ``(value, label)`` pairs, as for ``Select``; ``value`` is the subset that
    starts ticked. A submit sends the ticked values as a list under ``name`` — ``[]`` when none is
    ticked — so the handler's model takes ``list[str]``; ``on_change`` receives the whole list as it
    changes, and ``bind=`` stores a list. Each value is checked against the options, also in a submit: a
    forged one is refused with a field error and the handler does not run (``any_value=True`` turns the check
    off, as for ``Select``).
    ``required=True`` asks the browser for at least one ticked box. ``columns=n`` lays the options out
    in ``n`` equal columns (one on mobile); ``direction="horizontal"`` puts them on one row.

    Raises:
        ValueError: ``options`` is empty, or an option's value is empty or repeated.
    """
    if bind is not None:
        value, on_change = _bound(bind, on_change, "on_change")
    choices = _choices(options)
    if not choices or len(choices) != len(options) or any(not v for v, _ in choices):
        raise ValueError("CheckboxGroup needs at least one option, each with its own non-empty value")
    name = name or _name_from(label)
    control_id = dom_id(name)
    chosen = set(value)
    boxes = [
        h(
            "label",
            h(
                "input",
                type="checkbox",
                id=f"{control_id}-{i}",
                name=name,
                value=choice,
                checked=choice in chosen,
                required=required,
                disabled=disabled,
                style=CHECKBOX,
            ),
            h("span", text),
            for_=f"{control_id}-{i}",
            style=merge(CHECK_ROW, Style(opacity=0.6, cursor="not-allowed") if disabled else None),
        )
        for i, (choice, text) in enumerate(choices)
    ]
    options_node = (
        Grid(*boxes, columns=columns) if columns is not None else h("div", *boxes, style=RADIO_OPTIONS[direction])
    )
    if disabled:
        on_change = None
    if not any_value:
        attrs[CHOICES] = True
        on_change = _many_of_options(on_change, name, choices)
    group = h(
        "fieldset",
        h("legend", label, class_="rw-sr-only" if hide_label else None, style=None if hide_label else LEGEND),
        options_node,
        id=control_id,
        role="group",
        data_rw_checks=True,
        aria_required="true" if required else None,
        **_a11y(control_id, help, error),
        on_change=on_change,
        style=FIELDSET,
        **attrs,
    )
    return h(
        "div",
        group,
        *_messages(control_id, name, help, error),
        data_rw_field=True,
        key=key,
        style=merge(FIELD, style),
    )


def _many_of_options(handler: EventValue, name: str, choices: list[tuple[str, str]]) -> EventValue:
    allowed = {value for value, _ in choices}
    return each_handler(handler, lambda fn: many_of(fn, name, allowed, Message("rw.choice.not_listed")))


def DatePicker(
    label: str,
    *,
    name: str | None = None,
    value: datetime.date | str | None = None,
    min: datetime.date | None = None,
    max: datetime.date | None = None,
    required: bool = False,
    disabled: bool = False,
    help: str | None = None,
    error: str | None = None,
    hide_label: bool = False,
    on_change: EventValue = None,
    bind: Binding | None = None,
    style: Style | None = None,
    key: str | int | None = None,
    **attrs: Any,
) -> Node:
    """A labelled date field: the browser's own ``<input type="date">`` with typed ``min`` and ``max``.

    The native control is a segmented text box (day, month and year, each with the arrow keys) with a
    calendar popup that browsers and screen readers already make accessible, in the user's own locale. There is
    no custom calendar. ``value`` is a ``datetime.date`` (an ISO string such as ``"2026-12-05"`` also works).

    ``on_change`` receives a ``datetime.date``, or ``None`` when the field is cleared. It runs on the browser's
    ``input`` event, debounced like ``Input``'s, because Chrome reports every digit typed into the year as a new
    date. A date that is malformed, before ``min`` or after ``max`` is refused with a field error and the handler
    does not run, whatever the browser sent. ``bind=`` stores a ``date`` (or, if the state holds a string, its
    ISO text).
    """
    if bind is not None:
        value, on_change = _bound(bind, on_change, "on_change")
    name = name or _name_from(label)
    control_id = dom_id(name)
    if isinstance(value, datetime.datetime):
        value = value.date()
    handler = None
    if on_change is not None and not disabled:
        handler = each_handler(on_change, lambda fn: a_date(fn, name, minimum=min, maximum=max, required=required))
    control = h(
        "input",
        id=control_id,
        name=name,
        type="date",
        value=value.isoformat() if isinstance(value, datetime.date) else value,
        min=min.isoformat() if min is not None else None,
        max=max.isoformat() if max is not None else None,
        required=required,
        disabled=disabled,
        **_a11y(control_id, help, error),
        on_input=handler,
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


def Combobox(
    label: str,
    options: Sequence[Option],
    *,
    name: str | None = None,
    value: str | None = None,
    value_label: str | None = None,
    allow_custom: bool = False,
    on_search: Callable[..., Any] | None = None,
    max_options: int = DEFAULT_MAX_OPTIONS,
    max_length: int = DEFAULT_MAX_LENGTH,
    placeholder: str | None = None,
    required: bool = False,
    disabled: bool = False,
    help: str | None = None,
    error: str | None = None,
    hide_label: bool = False,
    on_change: EventValue = None,
    bind: Binding | None = None,
    style: Style | None = None,
    key: str | int | None = None,
    **attrs: Any,
) -> Node:
    """A text box with a list of matching options: type to narrow the list, then pick one.

    Follows the WAI-ARIA Authoring Practices *Combobox* pattern, editable with list autocomplete: the box has
    ``role="combobox"``, ``aria-autocomplete="list"``, ``aria-expanded`` and ``aria-controls``, the list is a
    ``listbox`` of ``option`` elements, and focus stays in the box while ``aria-activedescendant`` names the
    highlighted option. Down and Up open the list and move through it (wrapping), Enter picks the highlighted
    option, Escape closes the list, Alt+Down opens it, and Tab leaves; the list also opens as you type. A live
    region says how many options match.

    ``options`` are values or ``(value, label)`` pairs. With the default ``allow_custom=False`` the box
    must end up on one of them: the form value (``name``) is the option's *value*, text that matches no
    option is put back to the chosen option's label when the box loses focus, and an empty box clears the choice.
    ``on_change`` receives the value, and a value that is not one of the options (a forged request) is refused
    with a field error and the handler does not run. With ``allow_custom=True`` the options are only suggestions,
    the box's text is the value (at most ``max_length`` characters) and a pair's value is what a pick puts in it.

    A static list is filtered in the browser, with no round trip, and may have up to ``max_options`` entries.
    To load options from the server as the user types, pass ``on_search``: a handler that receives the text
    (debounced by the runtime, and refused when longer than ``max_length``) and puts matching options in state,
    which you pass back as ``options``. The browser then does not filter. Only the first ``max_options`` are shown
    (the list says so to screen readers) and only those can be chosen. ``value_label`` is the text for ``value``
    when it is not among ``options``, as happens once a new search replaced them.

    Raises:
        ValueError: a static list (no ``on_search``) has more than ``max_options`` entries.
    """
    if bind is not None:
        value, on_change = _bound(bind, on_change, "on_change")
    remote = on_search is not None
    choices = _choices(options)
    more = len(choices) > max_options
    if more and not remote:
        raise ValueError(f"Combobox shows at most {max_options} options; pass on_search= to load them from the server")
    choices = choices[:max_options]
    name = name or _name_from(label)
    control_id = dom_id(name)
    listbox_id = f"{control_id}-listbox"
    labels = dict(choices)
    shown_text = (value or "") if allow_custom else (value_label or labels.get(value or "", value or ""))
    mine = {"required": required, "disabled": disabled}
    enabled = not disabled
    on_value = None
    if enabled and on_change is not None:
        on_value = (
            _text_checked(on_change, name, max_length)
            if allow_custom
            else _one_of_options(on_change, name, [*choices, *([] if required else [("", "")])])
        )
    on_typing = text_of(on_search, name, _too_long(max_length)) if on_search is not None and enabled else None
    box = h(
        "input",
        id=control_id,
        type="text",
        role="combobox",
        value=shown_text,
        name=name if allow_custom else None,
        placeholder=placeholder,
        maxlength=max_length,
        autocomplete="off",
        aria_autocomplete="list",
        aria_expanded="false",
        aria_controls=listbox_id,
        **mine,
        **_a11y(control_id, help, error),
        on_input=on_typing,
        on_change=on_value if allow_custom else None,
        style=CONTROL,
        **attrs,
    )
    hidden = (
        None
        if allow_custom
        else h("input", type="hidden", name=name, value=value or "", data_label=shown_text, on_change=on_value)
    )
    items = [
        h(
            "li",
            text,
            id=f"{control_id}-option-{i}",
            role="option",
            data_value=choice,
            data_current=True if choice == value else None,
            aria_selected="false",
            key=choice,
            style=OPTION,
        )
        for i, (choice, text) in enumerate(choices)
    ]
    listbox = h("ul", *items, id=listbox_id, role="listbox", aria_label=label, hidden=True, style=LISTBOX)
    status = h("p", role="status", class_="rw-sr-only")
    wrapper = h(
        "div",
        box,
        hidden,
        listbox,
        status,
        data_rw_combobox=True,
        data_rw_choices=True if not remote and not allow_custom else None,
        data_rw_remote=True if remote else None,
        data_rw_more=max_options if more else None,
        style=COMBOBOX,
    )
    return _field(
        label,
        control_id,
        name,
        wrapper,
        help=help,
        error=error,
        hide_label=hide_label,
        style=style,
        key=key,
        standalone=True,
    )


def _too_long(limit: int) -> Callable[[str], str | None]:
    def check(text: str) -> str | None:
        return Message("rw.text.too_long", count=limit) if len(text) > limit else None

    return check


def _text_checked(handler: EventValue, name: str, limit: int) -> EventValue:
    return each_handler(handler, lambda fn: text_of(fn, name, _too_long(limit)))
