"""Server handlers that stand between the browser and the handler a developer passed in.

A component that offers a fixed set of choices installs one of these instead of the developer's
handler, so a value the component never offered (a forged request) never reaches that handler.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection
from datetime import date
from typing import Any

from .. import markers
from ..binding import bind_payload, check_signature
from ..errors import FieldError
from ..events import Event
from ..messages import Message
from ..rendering.builder import EventValue

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_MARKS = (markers.LIMIT, markers.HUMAN, markers.TIMEOUT, markers.THREADED)


def _inherit_marks(source: Callable[..., Any], target: Callable[..., Any]) -> None:
    """Keep ``@limit``, ``@human``, ``@timeout`` and ``@threaded`` working on the handler that is wrapped.

    A rate limit is counted under the handler's name, so the wrapper takes it over too.
    """
    target.__qualname__ = getattr(source, "__qualname__", target.__qualname__)
    for name in _MARKS:
        if hasattr(source, name):
            setattr(target, name, getattr(source, name))


def _stand_for(source: Callable[..., Any], target: Callable[..., Any], field: str = "") -> None:
    """Make ``target``, which checks what the control ``field`` sent, count as ``source`` everywhere else."""
    _inherit_marks(source, target)
    setattr(target, markers.HANDLES, (source, field))


def each_handler(value: EventValue, wrap: Callable[[Callable[..., Any]], Callable[..., Any]]) -> EventValue:
    """``value`` (what ``on_change=`` takes) with ``wrap`` applied to each server handler (not to ``js.*``)."""
    if isinstance(value, list):
        return [wrap(item) if callable(item) else item for item in value]
    return wrap(value) if callable(value) else value


def _call(handler: Callable[..., Any], value: Any) -> Any:
    """Run ``handler`` with ``value`` as with any event's: not at all if it takes no argument, and validated
    as its annotation says if it has one."""
    return handler(*bind_payload(handler, "change", {"value": value}))


def form_of(
    handler: Callable[..., Any], *, hidden: Collection[str], blank_is_none: Collection[str], boxes: Collection[str]
) -> Callable[..., Any]:
    """A submit handler that does not see the ``hidden`` fields, whoever sent them, and sees ``None`` for the
    ``blank_is_none`` ones left empty and ``False`` for the ``boxes`` left unticked (a browser sends nothing)."""
    check_signature(handler, "submit")  # as h() does: a wrong handler is an error as the page renders

    def submitted(event: Event) -> Any:
        form = dict.fromkeys(boxes, False) | {
            name: None if value == "" and name in blank_is_none else value
            for name, value in event.form.items()
            if name not in hidden
        }
        return handler(*bind_payload(handler, "submit", {"form": form}))

    _stand_for(handler, submitted)
    return submitted


def one_of(handler: Callable[..., Any], field: str, allowed: Collection[str], message: str) -> Callable[..., Any]:
    """A handler that passes the browser's value on to ``handler`` only if it is in ``allowed``.

    Anything else is refused with a field error (``message``) and ``handler`` does not run.
    """

    def checked(value: str) -> Any:
        if value not in allowed:
            raise FieldError(field, message)
        return _call(handler, value)

    _stand_for(handler, checked, field)
    return checked


def many_of(handler: Callable[..., Any], field: str, allowed: Collection[str], message: str) -> Callable[..., Any]:
    """A handler that passes the browser's list of values on to ``handler`` only if each is in ``allowed``.

    Anything else is refused with a field error (``message``) and ``handler`` does not run.
    """

    def checked(values: list[str]) -> Any:
        for value in values:
            if value not in allowed:
                raise FieldError(field, message)
        return _call(handler, values)

    _stand_for(handler, checked, field)
    return checked


def text_of(handler: Callable[..., Any], field: str, check: Callable[[str], str | None]) -> Callable[..., Any]:
    """A handler that passes the browser's text on to ``handler`` unless ``check`` returns a complaint."""

    def checked(value: str) -> Any:
        complaint = check(value)
        if complaint is not None:
            raise FieldError(field, complaint)
        return _call(handler, value)

    _stand_for(handler, checked, field)
    return checked


def a_date(
    handler: Callable[..., Any], field: str, *, minimum: date | None, maximum: date | None, required: bool
) -> Callable[..., Any]:
    """A handler that turns the browser's ``YYYY-MM-DD`` text into a ``date`` for ``handler``.

    An empty value gives ``None``, unless ``required``. A date that is malformed, or before ``minimum`` or after
    ``maximum``, is refused with a field error and ``handler`` does not run.
    """

    def checked(value: str) -> Any:
        if value == "":
            if required:
                raise FieldError(field, Message("rw.date.required"))
            return _call(handler, None)
        try:
            if not _ISO_DATE.fullmatch(value):
                raise ValueError(value)  # fromisoformat also takes forms a date input never sends
            chosen = date.fromisoformat(value)
        except ValueError:
            raise FieldError(field, Message("rw.date.invalid")) from None
        if minimum is not None and chosen < minimum:
            raise FieldError(field, Message("rw.date.too_early", date=minimum))
        if maximum is not None and chosen > maximum:
            raise FieldError(field, Message("rw.date.too_late", date=maximum))
        return _call(handler, chosen)

    _stand_for(handler, checked, field)
    return checked


def forwarding(handler: Callable[..., Any], *args: Any) -> Callable[[], Any]:
    """A handler without payload that calls ``handler(*args)``: the browser sends nothing the handler uses."""

    def forward() -> Any:
        return handler(*args)

    _inherit_marks(handler, forward)
    return forward


def toggling(handler: Callable[..., Any], on: Callable[[bool], Any]) -> Callable[..., Any]:
    """A handler for a checkbox: the browser's ``True``/``False`` goes through ``on`` to ``handler``."""

    def toggled(checked: bool) -> Any:
        return handler(on(checked))

    _inherit_marks(handler, toggled)
    return toggled
