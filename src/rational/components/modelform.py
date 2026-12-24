"""``ModelForm``: a form generated from a Pydantic model."""

from __future__ import annotations

import datetime
import enum
import types
from collections.abc import Mapping
from typing import Any, Literal, Union, get_args, get_origin

from pydantic import AliasChoices, AliasPath, BaseModel
from pydantic.fields import FieldInfo

from ..messages import render_text
from ..rendering.builder import EventValue
from ..rendering.nodes import Node
from ..styling.style import Style
from ._handlers import each_handler, form_of
from .basic import Button
from .forms import Checkbox, Form, Input, Select, Textarea
from .pickers import Combobox, DatePicker, RadioGroup

LONG_TEXT = 200  # a max_length above this gets a textarea
RADIO_MAX = 4  # a required choice of up to this many options gets radio buttons, more get a select


def _unwrap(annotation: Any) -> Any:
    """``X | None`` and ``Optional[X]`` become ``X``."""
    if get_origin(annotation) in (Union, types.UnionType):
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


def _constraint(info: FieldInfo, *names: str) -> Any:
    for item in info.metadata:
        for name in names:
            value = getattr(item, name, None)
            if value is not None:
                return value
    return None


def _label(name: str, info: FieldInfo) -> str:
    return info.title or name.replace("_", " ").strip().capitalize()


def _options(annotation: Any) -> list[tuple[str, str]] | None:
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        if all(isinstance(m.value, str) for m in annotation):
            return [(m.value, m.name.replace("_", " ").capitalize()) for m in annotation]
        return None
    if get_origin(annotation) is Literal:
        values = get_args(annotation)
        if values and all(isinstance(v, str) for v in values):
            return [(v, v) for v in values]
    return None


def _date_limits(info: FieldInfo) -> dict[str, Any]:
    """``min`` and ``max`` of a ``date`` field. They are inclusive, so ``gt`` and ``lt`` move by a day."""
    day = datetime.timedelta(days=1)
    low, high = _constraint(info, "ge"), _constraint(info, "le")
    above, below = _constraint(info, "gt"), _constraint(info, "lt")
    return {
        "min": low if low is not None else above + day if above is not None else None,
        "max": high if high is not None else below - day if below is not None else None,
    }


def _choice(
    options: list[tuple[str, str]],
    info: FieldInfo,
    label: str,
    value: Any,
    required: bool,
    common: dict[str, Any],
    *,
    optional: bool,
) -> Node:
    """Radio buttons for a few options that must be answered, a select otherwise.

    ``json_schema_extra={"widget": "select" | "radio" | "combobox"}`` chooses.
    """
    extra = info.json_schema_extra
    widget = extra.get("widget") if isinstance(extra, dict) else None
    if widget is None and not optional and len(options) <= RADIO_MAX:
        widget = "radio"
    if widget != "combobox":
        common = {**common, "any_value": True}  # the model checks it, and names every wrong field at once
    if widget == "radio":
        return RadioGroup(label, options, value=value, required=required, **common)
    if widget == "combobox":
        return Combobox(label, options, value=value or "", required=required, **common)
    if not required:
        options = [("", ""), *options]
    return Select(label, options, value=value, required=required, **common)


def _initial(values: Mapping[str, Any] | BaseModel | None, name: str, info: FieldInfo) -> Any:
    if isinstance(values, BaseModel):
        value = getattr(values, name, None)
    elif values is not None and name in values:
        value = values[name]
    elif info.is_required() or info.default is None or callable(info.default_factory):
        return None
    else:
        value = info.default
    return value.value if isinstance(value, enum.Enum) else value


def _control(
    name: str,
    info: FieldInfo,
    value: Any,
    error: str | None,
    disabled: bool,
) -> Node:
    annotation = _unwrap(info.annotation)
    label = _label(name, info)
    required = info.is_required()
    common: dict[str, Any] = {"name": name, "help": info.description, "error": error, "disabled": disabled}

    if annotation is bool:
        return Checkbox(label, checked=bool(value), **common)
    if annotation is datetime.date:
        return DatePicker(label, value=value, required=required, **common, **_date_limits(info))
    options = _options(annotation)
    if options is not None:
        return _choice(options, info, label, value, required, common, optional=annotation is not info.annotation)
    max_length = _constraint(info, "max_length")
    extra = info.json_schema_extra
    widget = extra.get("widget") if isinstance(extra, dict) else None
    if annotation is str and (widget == "textarea" or (max_length and max_length > LONG_TEXT)):
        return Textarea(label, value=value, required=required, maxlength=max_length, **common)
    input_type, attrs = _input_type(name, annotation, info, widget)
    if annotation is str:
        attrs["minlength"] = _constraint(info, "min_length")
        attrs["maxlength"] = max_length
    if input_type == "password":
        value = None  # never echo a password back into the page
    return Input(label, value=value, type=input_type, required=required, **common, **attrs)


def _input_type(name: str, annotation: Any, info: FieldInfo, widget: Any) -> tuple[str, dict[str, Any]]:
    """The ``<input type>`` for a field, and the attributes that come with it."""
    if annotation in (int, float):
        attrs = {"min": _constraint(info, "ge", "gt"), "max": _constraint(info, "le", "lt")}
        if annotation is float:
            attrs["step"] = "any"
        return "number", attrs
    if widget in ("password", "email", "url", "tel", "date", "time", "search"):
        return str(widget), {}
    lowered = name.lower()
    if "password" in lowered:
        return "password", {"autocomplete": "current-password"}
    if "email" in lowered:
        return "email", {"autocomplete": "email"}
    return "text", {}


def _sent_as(name: str, info: FieldInfo) -> set[str]:
    """Every name under which a form could set the field."""
    validation = info.validation_alias
    choices = validation.choices if isinstance(validation, AliasChoices) else [validation]
    names = [choice.path[0] if isinstance(choice, AliasPath) else choice for choice in choices]
    return {str(alias) for alias in (name, info.alias, *names) if alias is not None}


def ModelForm(
    model: type[BaseModel],
    *,
    on_submit: EventValue = None,
    values: Mapping[str, Any] | BaseModel | None = None,
    errors: Mapping[str, str] | None = None,
    submit_label: str | None = None,
    exclude: tuple[str, ...] = (),
    disabled: bool = False,
    style: Style | None = None,
    key: str | int | None = None,
    **attrs: Any,
) -> Node:
    """A form with one labelled control per field of a Pydantic ``model``.

    Control choice follows the annotation: ``str`` is a text input (a textarea for
    ``json_schema_extra={"widget": "textarea"}`` or a large ``max_length``), ``int`` and
    ``float`` are number inputs, ``bool`` a checkbox, and ``Literal[...]``/``Enum`` of
    strings a select. ``Field(title=, description=)`` give the label and help text, and
    ``min_length``/``max_length``/``ge``/``le`` become the matching HTML attributes. Fields named
    ``*password*`` and ``*email*`` get the right input type. Annotate the handler's parameter with the
    same model and a failed validation is shown under the right field automatically.

    Fields named in ``exclude`` (and those with ``Field(exclude=True)``) are not in the form, and the handler
    does not get them even if a forged request sends them: the model's defaults apply. An optional field that
    is not text and was left empty is ``None``.
    """
    errors = errors or {}
    fields = model.model_fields
    left_out = {name for name, info in fields.items() if name in exclude or info.exclude}
    hidden = {alias for name in left_out for alias in _sent_as(name, fields[name])}
    optional = {name for name, info in fields.items() if _unwrap(info.annotation) not in (info.annotation, str)}
    # Without these, a box that starts ticked could not be unticked: the model's default would apply.
    boxes = {
        name
        for name, info in fields.items()
        if _unwrap(info.annotation) is bool and not info.is_required() and info.default is not None
    } - left_out
    on_submit = each_handler(on_submit, lambda fn: form_of(fn, hidden=hidden, blank_is_none=optional, boxes=boxes))
    controls = [
        _control(name, info, _initial(values, name, info), errors.get(name), disabled)
        for name, info in fields.items()
        if name not in left_out
    ]
    return Form(
        *controls,
        Button(
            render_text("rw.form.submit") if submit_label is None else submit_label, type="submit", disabled=disabled
        ),
        on_submit=None if disabled else on_submit,
        style=style,
        key=key,
        **attrs,
    )
