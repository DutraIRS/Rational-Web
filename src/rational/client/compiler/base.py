"""The compiler's output and errors, and the small helpers every part uses."""

from __future__ import annotations

import math
from dataclasses import dataclass

from ...styling.style import Style
from .tables import RESERVED


class ClientCompileError(TypeError):
    """Code in a client component that cannot run in the browser. The message says where and why."""


@dataclass(frozen=True)
class ClientModule:
    """The compiled JavaScript of one client component class."""

    key: str
    js: str
    styles: tuple[Style, ...]
    digest: str
    mount_error: str | None = None  # why mount() cannot run in the browser, if it cannot
    children: tuple[type, ...] = ()  # client components this one creates in the browser (their scripts are needed)
    origins: tuple[str, ...] = ()  # other sites its code loads JavaScript modules from (for the page's CSP)
    translates: bool = False  # calls self.t(): its page gives the browser the app's catalogs
    english: tuple[str, ...] = ()  # the framework's message keys it names (rw.*): their English texts go along

    @property
    def path(self) -> str:
        """The URL the module's script is served at."""
        return f"/_rational/c/{self.digest}.js"


def module_key(cls: type) -> str:
    """The key that identifies a component class: its module and qualified name."""
    return f"{cls.__module__}.{cls.__qualname__}"


def js_name(name: str) -> str:
    """A Python name as a JavaScript name: a reserved JavaScript word gets a ``$`` suffix."""
    return name + "$" if name in RESERVED else name


def number(value: float) -> str:
    """A float as a JavaScript number: ``NaN`` and ``Infinity`` are spelled the JavaScript way."""
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    return repr(value)
