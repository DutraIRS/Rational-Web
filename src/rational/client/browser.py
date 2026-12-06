"""What client code reaches in the browser: elements (``Ref``), the page's JavaScript (``browser``),
and JavaScript modules (``npm()``, ``js_module()``).

Values that come from here are JavaScript values: their attributes and methods are JavaScript's, and
calls on them are compiled as they are written. See :doc:`/client-components`.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, get_args, get_origin
from urllib.parse import urlsplit

__all__ = ["BrowserOnlyError", "JSValue", "Ref", "browser", "js_module", "new", "npm"]


class _JSMark:
    def __repr__(self) -> str:
        return "JSValue"


_JS = _JSMark()

JSValue = Annotated[Any, _JS]
"""Annotate a parameter with it to say it holds a JavaScript value: ``def resized(self, entries: JSValue)``.
Its attributes and methods are then JavaScript's."""


def is_js_annotation(annotation: Any) -> bool:
    """True for ``JSValue``, also when annotations are strings (``from __future__ import annotations``)."""
    if isinstance(annotation, str):
        return annotation.rsplit(".", 1)[-1] == "JSValue"
    return get_origin(annotation) is Annotated and _JS in get_args(annotation)[1:]


class BrowserOnlyError(RuntimeError, AttributeError):
    """Browser-only code was run on the server. An ``AttributeError`` too, so ``getattr(x, name, default)``
    and ``hasattr`` on ``browser`` behave."""


def _browser_only(what: str) -> BrowserOnlyError:
    return BrowserOnlyError(
        f"{what} only exists in the browser: use it in hydrated(), in event handlers, or in methods they call"
    )


class Foreign:
    """Something client code reaches in the browser. On the server, using it raises ``RuntimeError``."""

    __slots__ = ()


class Browser(Foreign):
    """The page's global scope (JavaScript's ``globalThis``): ``browser.localStorage``,
    ``browser.navigator.clipboard``, ``browser.document.title``, ``browser.setTimeout``..."""

    __slots__ = ()

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        raise _browser_only(f"browser.{name}")

    def __repr__(self) -> str:
        return "browser"


browser = Browser()


class JSModule(Foreign):
    """A JavaScript module, loaded in the browser with ``await module.load()``."""

    __slots__ = ("origin", "url")

    def __init__(self, url: str, origin: str | None) -> None:
        self.url = url
        self.origin = origin  # another site's origin, which the page's CSP must allow; None for the app's own

    def load(self) -> Any:
        """Load the module and return its exports (``lib.default`` is its default export). Browser only."""
        raise _browser_only(f"the module {self.url}")

    def __repr__(self) -> str:
        return f"<JavaScript module {self.url}>"


_SPEC = re.compile(
    r"(@[a-z0-9~-][a-z0-9._~-]*/)?[a-z0-9~-][a-z0-9._~-]*"  # [@scope/]name
    r"@\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?"  # @exact version
    r"(/[A-Za-z0-9._~-]+)*"  # /sub/path
)


def _origin(url: str, what: str) -> str:
    parts = urlsplit(url)
    local = parts.hostname in ("localhost", "127.0.0.1", "::1")
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise ValueError(f"{what} must be an https:// address, not {url!r}")
    if not parts.netloc or parts.query or parts.fragment or parts.username:
        raise ValueError(f"{what} must be a plain address, not {url!r}")
    return f"{parts.scheme}://{parts.netloc}"


def npm(spec: str, *, cdn: str = "https://esm.sh/") -> JSModule:
    """A package from npm, served as a JavaScript module by ``cdn``: ``npm("canvas-confetti@1.9.3")``.

    The version must be exact, so every visitor runs the code you tested. The CDN's origin is added to the
    page's Content-Security-Policy. Raises ``ValueError`` for a version range or a CDN that is not https.
    """
    if not _SPEC.fullmatch(spec):
        raise ValueError(f"npm({spec!r}): give the package with an exact version, such as npm('canvas-confetti@1.9.3')")
    if not cdn.endswith("/"):
        raise ValueError(f"cdn must end with '/', not {cdn!r}")
    return JSModule(cdn + spec, _origin(cdn, "cdn"))


def js_module(url: str) -> JSModule:
    """A JavaScript module file: one of your app's (``js_module("/static/chart.js")``) or another site's
    (``https://...``, whose origin is added to the page's Content-Security-Policy)."""
    if url.startswith("/") and not url.startswith("//"):
        return JSModule(url, None)
    return JSModule(url, _origin(url, "js_module()"))


def new(constructor: Any, /, *args: Any, **options: Any) -> Any:
    """``new constructor(*args)`` in JavaScript: ``new(browser.Date)``, ``new(lib.Chart, canvas, config)``.

    Keyword arguments become one options object, passed last. Browser only.
    """
    raise _browser_only("new()")


class Ref:
    """An element of a client component, reached from its code: ``canvas = Ref()`` on the class,
    ``h("canvas", ref=self.canvas)`` in ``render()``, and ``self.canvas.current`` in ``hydrated()`` or a
    handler. ``current`` is ``None`` on the server, and while no element has the ref."""

    __slots__ = ("name",)

    def __init__(self) -> None:
        self.name = ""

    def __set_name__(self, owner: type, name: str) -> None:
        self.name = name

    @property
    def rw_ref_name(self) -> str:
        """The name the element is marked with (``data-rw-ref``)."""
        if not self.name:
            raise TypeError("a Ref must be a class attribute of a client component: canvas = Ref()")
        return self.name

    @property
    def current(self) -> None:
        """The element in the browser; always ``None`` on the server."""
        return None

    def __repr__(self) -> str:
        return f"Ref({self.name!r})"
