"""Retiring a public name: it keeps working, and says what to use instead (the policy is in docs/stability.rst).

Rational's own code never uses a deprecated name, and its tests turn these warnings into errors.
"""

from __future__ import annotations

import functools
import sys
import warnings
from collections.abc import Callable, Mapping
from typing import Any, TypeVar

F = TypeVar("F", bound=Callable[..., Any])


def warn_deprecated(what: str, instead: str, since: str, *, stacklevel: int = 2) -> None:
    """Warn that ``what`` is deprecated. ``stacklevel`` 2 blames the line that called the caller of this."""
    message = f"{what} is deprecated since Rational Web {since}; use {instead}"
    warnings.warn(message, DeprecationWarning, stacklevel=stacklevel + 1)


def deprecated(instead: str, *, since: str) -> Callable[[F], F]:
    """Mark a function, method or component function that is going away::

    @deprecated("Column()", since="1.2")
    def VStack(*children): ...
    """

    def decorator(fn: F) -> F:
        note = f"Deprecated since {since}: use {instead}."

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            warn_deprecated(f"{fn.__qualname__}()", instead, since)
            return fn(*args, **kwargs)

        wrapper.__doc__ = f"{fn.__doc__}\n\n{note}" if fn.__doc__ else note
        return wrapper  # type: ignore[return-value]

    return decorator


def renamed_arguments(names: Mapping[str, str], *, since: str) -> Callable[[F], F]:
    """Keep accepting the old names of a function's keyword arguments::

    @renamed_arguments({"colour": "color"}, since="1.2")
    def Badge(text, *, color=None): ...
    """

    def decorator(fn: F) -> F:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            for old in names.keys() & kwargs.keys():
                new = names[old]
                if new in kwargs:
                    raise TypeError(f"{fn.__qualname__}() got both {new}= and its old name {old}=")
                warn_deprecated(f"{fn.__qualname__}({old}=...)", f"{new}=", since)
                kwargs[new] = kwargs.pop(old)
            return fn(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorator


def renamed_names(module: str, names: Mapping[str, str], *, since: str) -> Callable[[str], Any]:
    """A module's ``__getattr__`` that still finds its old names, given as ``{"Old": "New"}``::

    __getattr__ = renamed_names(__name__, {"Dialog": "Modal"}, since="1.2")
    """

    def find(name: str) -> Any:
        if name not in names:
            raise AttributeError(f"module {module!r} has no attribute {name!r}")
        warn_deprecated(f"{module}.{name}", f"{module}.{names[name]}", since)
        return getattr(sys.modules[module], names[name])

    return find
