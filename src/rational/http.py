"""HTTP conventions shared by pages, the event endpoint and remote services."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from fastapi import Request, WebSocket
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .security import same_text

if TYPE_CHECKING:
    from .context import Context
    from .session import Session

log = logging.getLogger("rational")

SESSION_COOKIE = "rw_sid"
THEME_COOKIE = "rw_theme"
CSRF_HEADER = "x-rw-csrf"
_SECURITY_HEADERS = {
    b"x-content-type-options": b"nosniff",
    b"referrer-policy": b"strict-origin-when-cross-origin",
    b"x-frame-options": b"SAMEORIGIN",
}


def from_a_visitor(conn: Request) -> bool:
    """Whether the request names who sends it (a cookie, an ``Authorization`` header): its answer may be theirs."""
    return "cookie" in conn.headers or "authorization" in conn.headers


def cache_control(declared: str | None, default: str, *, visitor: bool) -> str:
    """The ``Cache-Control`` of an answer: ``declared`` or ``default``, kept out of shared caches for a visitor.

    For a visitor, a value that does not already say ``private`` or ``no-store`` becomes ``private, no-cache``
    (``private, no-store`` if ``default`` is ``no-store``): a shared cache that stored one person's answer
    would otherwise give it to the next, even after asking with ``If-None-Match``.
    """
    value = declared or default
    if not visitor or "private" in value or "no-store" in value:
        return value
    return "private, no-store" if default == "no-store" else "private, no-cache"


def base_path(request: Request) -> str:
    """The URL prefix the app is served under (ASGI ``root_path``): ``""`` or e.g. ``"/app"``."""
    return str(request.scope.get("root_path", "")).rstrip("/")


def json_error(
    status: int,
    code: str,
    message: str,
    *,
    details: Any = None,
    headers: Mapping[str, str] | None = None,
    context: Context | None = None,
    **extra: Any,
) -> JSONResponse:
    """The one error shape every Rational endpoint returns: ``{"error": {code, message, details?}}``.

    With a ``context``, the framework's own messages in it are in the visitor's language.
    """
    error: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    if context is not None:
        error = context.localize(error)
    return JSONResponse(
        {**extra, "error": error}, status_code=status, headers={"Cache-Control": "no-store", **(headers or {})}
    )


def declared_length(request: Request) -> int:
    """The body size the request announces; 0 if it does not say (chunked encoding)."""
    declared = request.headers.get("content-length", "")
    return int(declared) if declared.isdecimal() else 0


def csrf_ok(request: Request, session: Session) -> bool:
    """True if the request's CSRF header matches the session's token."""
    return same_text(request.headers.get(CSRF_HEADER, ""), session.csrf)


def same_origin(websocket: WebSocket, extra: Sequence[str] = ()) -> bool:
    """True if a WebSocket handshake comes from this site's pages (or from an origin in ``extra``).

    Browsers send cookies on cross-site WebSocket handshakes, so this is what stops another site
    from connecting as the visitor.
    """
    origin, host = websocket.headers.get("origin"), websocket.headers.get("host")
    if not origin:
        return False
    try:
        return origin in extra or (bool(host) and urlsplit(origin).netloc == host)
    except ValueError:  # not a URL
        return False


def is_local_path(value: str) -> bool:
    """True if ``value`` is a path on this site (``"/orders?page=2"``), not a URL to another origin.

    Besides ``https://host`` it refuses ``//host`` and ``/\\host``, and any whitespace or control
    character, because browsers strip those before they parse a URL (``/<TAB>/host`` is ``//host``).
    """
    return (
        value.startswith("/")
        and not value.startswith("//")
        and "\\" not in value
        and not any(ord(c) <= 0x20 or ord(c) == 0x7F for c in value)
    )


def local_path(value: str | None, default: str = "/") -> str:
    """``value`` if it is a path on this site, else ``default``.

    Use it on any redirect target taken from the request, such as a ``?next=`` parameter, so that a
    crafted link cannot send users to another site after they sign in (an open redirect).
    """
    return value if value and is_local_path(value) else default


def request_target(request: Request) -> str:
    """The path and query of ``request`` within the app (without the mount prefix)."""
    path, base = request.url.path, base_path(request)
    if base and path.startswith(base):
        path = path[len(base) :] or "/"
    return f"{path}?{request.url.query}" if request.url.query else path


def content_security_policy(
    nonce: str, *, inline_styles: bool = False, sources: Mapping[str, Sequence[str]] | None = None
) -> str:
    """The ``Content-Security-Policy`` of a page. ``sources`` adds origins to directives, by name."""
    extra = dict(sources or {})

    def directive(name: str, *own: str) -> str:
        return " ".join([name, *own, *extra.pop(name, ())])

    parts = [
        "default-src 'self'",
        directive("script-src", "'self'"),
        directive("style-src", "'self'", "'unsafe-inline'" if inline_styles else f"'nonce-{nonce}'"),
        directive("img-src", "'self'", "data:", "https:"),
    ]
    parts += [directive(name, "'self'") for name in list(extra)]  # frame-src, connect-src...
    parts += ["object-src 'none'", "base-uri 'self'", "frame-ancestors 'self'", "form-action 'self'"]
    return "; ".join(parts)


class ScopedCORS:
    """CORS for the API prefix only; pages and framework assets never get cross-origin access.

    Credentials are never allowed: cross-origin callers authenticate with a bearer token
    (``App.authenticate``), not the session cookie.
    """

    def __init__(self, app: ASGIApp, *, prefix: str, origins: Sequence[str]) -> None:
        self.app = app
        self.prefix = prefix
        self.cors = CORSMiddleware(
            app,
            allow_origins=list(origins),
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type"],
            allow_credentials=False,
            max_age=600,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Apply CORS handling to requests under ``prefix``; every other request goes straight to the app."""
        path = str(scope.get("path", ""))
        covered = scope["type"] == "http" and (path == self.prefix or path.startswith(self.prefix + "/"))
        await (self.cors if covered else self.app)(scope, receive, send)


class SecurityHeadersMiddleware:
    """Apply baseline security headers to every HTTP response from the framework."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, adding the security headers that the response does not set itself."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers.extend((name, value) for name, value in _SECURITY_HEADERS.items() if name not in present)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_security_headers)


class BodyLimitMiddleware:
    """Refuse request bodies over ``limit`` bytes, before they fill the server's memory.

    A ``Content-Length`` over the limit is answered at once; a body that turns out longer while it
    is being read (chunked encoding) stops at the limit. Either way the answer is 413.
    """

    def __init__(self, app: ASGIApp, *, limit: int, exempt: Sequence[str] = ()) -> None:
        self.app = app
        self.limit = limit
        self.exempt = tuple(exempt)  # paths whose handler counts the bytes itself (uploads)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer 413 for a request body over ``limit`` bytes, by its declared length or as it is read."""
        if scope["type"] != "http" or str(scope["path"]).endswith(self.exempt):
            await self.app(scope, receive, send)
            return
        declared = next((value for name, value in scope["headers"] if name == b"content-length"), b"")
        if declared.isdigit() and int(declared) > self.limit:
            await json_error(413, "too_large", "Request body too large")(scope, receive, send)
            return
        received = 0

        async def limited() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.limit:
                    raise HTTPException(413, "Request body too large")
            return message

        await self.app(scope, limited, send)


class StaticDirectory(StaticFiles):
    """``app.static``: a directory of files. In debug mode it warns when a URL's capitals differ from the
    file's: Windows and macOS serve ``/static/Logo.svg`` from ``logo.svg``, Linux servers answer 404."""

    def __init__(self, *, directory: str, url: str, debug: Callable[[], bool]) -> None:
        super().__init__(directory=directory)
        self.url = url.rstrip("/")
        self.debug = debug
        self._warned: set[str] = set()

    def lookup_path(self, path: str) -> tuple[str, os.stat_result | None]:
        """Find the file as the base class does; in debug mode, warn once per path spelled with other capitals."""
        full_path, stat = super().lookup_path(path)
        if stat is not None and self.debug() and path not in self._warned:
            spelled = actual_spelling(str(self.directory), path)
            if spelled != path:
                self._warned.add(path)
                log.warning(
                    "%s/%s is served from %s here, but servers that tell capitals apart (Linux) answer 404: "
                    "write it as %s/%s",
                    self.url,
                    path.replace(os.sep, "/"),
                    spelled,
                    self.url,
                    spelled.replace(os.sep, "/"),
                )
        return full_path, stat


def actual_spelling(directory: str, path: str) -> str:
    """``path`` (relative to ``directory``) with each part spelled as it is on disk."""
    parts: list[str] = []
    for part in path.split(os.sep):
        try:
            names = os.listdir(os.path.join(directory, *parts))
        except OSError:  # gone, or not a directory: keep the rest as written
            names = []
        parts.append(next((name for name in names if name.casefold() == part.casefold() and part not in names), part))
    return os.sep.join(parts)
