"""``ErrorBoundary``: a part of the page that fails to render shows a fallback, and the rest of the page stays."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any, ClassVar

from ..component import Component
from ..messages import render_text
from ..rendering import h
from ..rendering.nodes import Node
from ..state import State
from ..styling import Style

FAILED = Style(padding="md", border=True, border_radius="md", background="surface", color="danger_text")
DETAILS = Style(margin=0, font_size="sm", white_space="pre-wrap", color="muted")


class ErrorBoundary(Component):
    """Render the children; if rendering one of them raises, show ``fallback`` in their place.

        ErrorBoundary(Chart(data=self.sales), fallback=Text("The chart is unavailable."))

    The exception is logged with the component and path it came from, and the rest of the page renders as
    usual. That holds for the first render and for a later one, when a component inside changes state and
    renders again. ``fallback`` is anything a component may render, or a function ``fallback(error, retry)``
    that builds it; calling ``retry()`` (from a "Try again" button, say) renders the children again::

        ErrorBoundary(Feed(), fallback=lambda error, retry: Button("Try again", on_click=retry))

    Without a ``fallback``, a short message says that this part of the page could not be shown (in the
    visitor's language), and in debug mode the exception follows it. ``on_error(error)`` is called too, to
    report the error elsewhere. A ``Redirect``, ``NotFound``, ``Forbidden`` or ``Unauthorized`` passes
    through: they answer the request on purpose. Errors in event handlers are not render errors: they reach
    the browser as before.
    """

    fallback: Any = None
    on_error: Callable[[Exception], Any] | None = None
    failed = State(False)
    _rw_catches: ClassVar[bool] = True

    def __init__(self, *children: Any, **props: Any) -> None:
        super().__init__(*children, **props)
        self._rw_error: Exception | None = None

    def caught(self, error: Exception) -> None:
        """Show the fallback from now on, for ``error``."""
        self._rw_error = error
        self.failed = True

    def retry(self) -> None:
        """Render the children again, as new: those that failed start over with fresh state."""
        for child in _components_in(self.children):
            if child._rw_runtime is None and child.cid is not None:  # unmounted when the boundary caught
                child.cid = child.path = None
                child._rw_state = {}
        self._rw_error = None
        self.failed = False

    def render(self) -> Any:
        """The children, or the fallback once one of them failed."""
        if not self.failed:
            return h("div", *self.children)
        if callable(self.fallback):
            return self.fallback(self._rw_error, self.retry)
        if self.fallback is not None:
            return self.fallback
        return self.default_fallback()

    def default_fallback(self) -> Any:
        """A short message, with the exception in debug mode."""
        parts: list[Any] = [h("p", render_text("rw.boundary.failed"))]
        app = self.context.app
        if app is not None and app.debug and self._rw_error is not None:
            error = self._rw_error
            parts.append(h("pre", f"{type(error).__name__}: {error}", style=DETAILS))
        return h("div", *parts, role="alert", style=FAILED)


def _components_in(items: Any) -> Iterator[Component]:
    """The components among ``items``, also inside elements, not inside other components (they make their own)."""
    for item in items:
        if isinstance(item, Component):
            yield item
        elif isinstance(item, Node):
            yield from _components_in(item.children)
        elif isinstance(item, list | tuple):
            yield from _components_in(item)
