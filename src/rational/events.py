"""Event payloads and declarative browser-local operations.

Python never runs in the browser. ``js.*`` builds a small, closed set of
operations that the runtime executes locally, with no server round trip.
Targets are CSS selectors; ``None`` means the element itself and
``"closest:<selector>"`` searches its ancestors.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from . import markers
from .rendering.nodes import HIGH_FREQUENCY_EVENTS, validate_attr
from .styling.theme import ThemeMode


@dataclass(frozen=True, slots=True)
class Event:
    """Generic payload for handlers annotated with ``event: Event``."""

    name: str
    value: Any = None
    key: str | None = None
    form: dict[str, Any] = field(default_factory=dict)
    data: dict[str, Any] = field(default_factory=dict)  # the typed payload (see ``rational.eventdata``), unvalidated


F = TypeVar("F", bound=Callable[..., Any])

MAX_THROTTLE_SECONDS = 60.0


def throttle(seconds: float) -> Callable[[F], F]:
    """Make the browser send this handler's event at most once every ``seconds``.

    Without it, ``on_pointermove``, ``on_scroll``, ``on_touchmove`` and ``on_dragover`` are sent at most every
    0.1 s, which keeps a moving pointer well inside the server's event rate (``Limits.event_rate``). A
    value in between is never lost: the newest one is sent when the wait is over. Decorate the function or
    method, not a bound method::

        @throttle(0.25)
        def scrolled(self, scroll: Scroll): ...

    A shorter wait than the default means more requests; raise ``Limits.event_rate`` with it.

    Raises:
        ValueError: ``seconds`` is not between 0 and a minute.
    """
    if not 0 < seconds <= MAX_THROTTLE_SECONDS:
        raise ValueError(f"throttle needs a number of seconds above 0 and up to {MAX_THROTTLE_SECONDS:g}")

    def decorator(fn: F) -> F:
        setattr(fn, markers.THROTTLE, max(1, round(seconds * 1000)))
        return fn

    return decorator


def throttle_ms(handler: Callable[..., Any], event: str) -> int | None:
    """The milliseconds ``@throttle`` set on ``handler``, or ``None``.

    Raises:
        TypeError: the handler is throttled but ``event`` is not one that is sent in a stream.
    """
    ms: int | None = getattr(handler, markers.THROTTLE, None)
    if ms is not None and event not in HIGH_FREQUENCY_EVENTS:
        raise TypeError(
            f"@throttle on the on_{event} handler {handler!r}: it applies to "
            f"{', '.join(f'on_{name}' for name in sorted(HIGH_FREQUENCY_EVENTS))}"
        )
    return ms


@dataclass(frozen=True, slots=True)
class ClientOp:
    """One browser-side operation made by ``js``: its name and its arguments."""

    op: str
    args: tuple[str | None, ...]

    def to_json(self) -> list[str | None]:
        """The operation as the list the browser runtime reads: its name, then its arguments."""
        return [self.op, *self.args]


class js:  # noqa: N801 - used as a namespace: js.toggle_class(...)
    """Operations that run in the browser, without a server round trip, for event handlers: ``on_click=js.hide()``."""

    @staticmethod
    def optimistic(*ops: ClientOp) -> ClientOp:
        """Apply ``ops`` at once and keep them until the server's patches arrive.

        If the event fails (or the network does) and the server did not re-render the surrounding
        component, the component is restored to how it looked before. Put it before the server handler:
        ``on_click=[js.optimistic(js.set_text("Saved")), self.save]``.
        """
        if not ops:
            raise ValueError("js.optimistic needs at least one operation")
        if any(op.op in ("confirm", "optimistic", "set_locale") for op in ops):
            raise ValueError("js.optimistic cannot wrap confirm, set_locale or another optimistic")
        return ClientOp("optimistic", (None, ops_json(ops)))

    @staticmethod
    def toggle_class(cls: str, target: str | None = None) -> ClientOp:  # noqa: PLW0211 - a CSS class
        """Add the CSS class ``cls`` to the target if it lacks it, remove it otherwise."""
        return ClientOp("toggle_class", (target, cls))

    @staticmethod
    def add_class(cls: str, target: str | None = None) -> ClientOp:  # noqa: PLW0211 - a CSS class
        """Add the CSS class ``cls`` to the target."""
        return ClientOp("add_class", (target, cls))

    @staticmethod
    def remove_class(cls: str, target: str | None = None) -> ClientOp:  # noqa: PLW0211 - a CSS class
        """Remove the CSS class ``cls`` from the target."""
        return ClientOp("remove_class", (target, cls))

    @staticmethod
    def set_attr(name: str, value: str, target: str | None = None) -> ClientOp:
        """Set an attribute. The renderer's rules apply: no ``on*``/``srcdoc``, no ``javascript:`` URLs."""
        validate_attr(name, value)
        return ClientOp("set_attr", (target, name, value))

    @staticmethod
    def toggle_attr(name: str, on: str = "true", off: str = "false", target: str | None = None) -> ClientOp:
        """Flip ``name`` between two values, e.g. ``aria-expanded``."""
        validate_attr(name, on)
        validate_attr(name, off)
        return ClientOp("toggle_attr", (target, name, on, off))

    @staticmethod
    def confirm(message: str) -> ClientOp:
        """Ask the user first; if they decline, the rest of the operations and the server event are skipped."""
        return ClientOp("confirm", (None, message))

    @staticmethod
    def focus(target: str) -> ClientOp:
        """Move keyboard focus to the target."""
        return ClientOp("focus", (target,))

    @staticmethod
    def set_theme(mode: ThemeMode) -> ClientOp:
        """Switch the theme to ``"light"``, ``"dark"`` or ``"system"``.

        Raises ``ValueError`` for any other mode.
        """
        if mode not in ("light", "dark", "system"):
            raise ValueError(f"unknown theme mode {mode!r}; use 'light', 'dark' or 'system'")
        return ClientOp("set_theme", (None, mode))

    @staticmethod
    def set_locale(tag: str) -> ClientOp:
        """Remember the language in a cookie and reload so the server renders it."""
        return ClientOp("set_locale", (None, tag))

    @staticmethod
    def toggle_theme() -> ClientOp:
        """Switch between the light and the dark theme."""
        return ClientOp("toggle_theme", (None,))

    @staticmethod
    def show(target: str | None = None) -> ClientOp:
        """Un-hide the target (removes the ``hidden`` attribute)."""
        return ClientOp("show", (target,))

    @staticmethod
    def hide(target: str | None = None) -> ClientOp:
        """Hide the target (sets the ``hidden`` attribute)."""
        return ClientOp("hide", (target,))

    @staticmethod
    def toggle(target: str | None = None) -> ClientOp:
        """Show the target if hidden, hide it otherwise."""
        return ClientOp("toggle", (target,))

    @staticmethod
    def remove(target: str | None = None) -> ClientOp:
        """Take the element out of the page (until the server next re-renders it)."""
        return ClientOp("remove", (target,))

    @staticmethod
    def set_text(text: str, target: str | None = None) -> ClientOp:
        """Replace the target's text with ``text``."""
        return ClientOp("set_text", (target, text))

    @staticmethod
    def set_value(value: str, target: str | None = None) -> ClientOp:
        """Set a form control's value (``""`` clears it)."""
        return ClientOp("set_value", (target, value))

    @staticmethod
    def copy(text: str | None = None, target: str | None = None) -> ClientOp:
        """Copy ``text`` (or, if omitted, the target's text) to the clipboard."""
        return ClientOp("copy", (target, text))

    @staticmethod
    def scroll_to(target: str) -> ClientOp:
        """Scroll the target into view."""
        return ClientOp("scroll_to", (target,))

    @staticmethod
    def open_dialog(target: str) -> ClientOp:
        """Open a ``<dialog>`` as a modal."""
        return ClientOp("open_dialog", (target,))

    @staticmethod
    def close_dialog(target: str | None = "closest:dialog") -> ClientOp:
        """Close a ``<dialog>``; by default the one around the element."""
        return ClientOp("close_dialog", (target,))


def ops_json(ops: Iterable[ClientOp]) -> str:
    """``ops`` as compact JSON, the way the browser runtime reads them from an attribute."""
    return json.dumps([op.to_json() for op in ops], separators=(",", ":"))
