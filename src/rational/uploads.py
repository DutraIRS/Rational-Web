"""The routes for files: ``POST /_rational/upload`` takes them in, ``GET /_rational/files/{token}`` serves them.

The browser runtime sends each file in a request of its own, as the raw body, with the page view, the handler
and the file's name in the query string. Nothing the browser says is trusted:

* the request needs the session cookie that the page view belongs to and that session's CSRF token, and
  must not come from another origin;
* the handler must be one that this page view rendered a file input for, and the input's own types and
  size (kept on the server) apply, never more than ``Limits.max_upload_bytes``;
* the rate limits, and the handler's ``@limit``, are counted before the body is read;
* the body is counted as it arrives and stops at the limit, whatever ``Content-Length`` says;
* the declared type is compared with the file's first bytes before anything is stored;
* the file is stored under a key made up here; its name is cleaned and kept only as data;
* if the upload fails, or the handler raises, whatever was stored is removed again.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import anyio
from fastapi import Request, Response
from fastapi.responses import FileResponse
from starlette.requests import ClientDisconnect

from . import access
from .bots import TooManyRequests
from .context import Context
from .errors import Forbidden
from .filetypes import HEAD_BYTES, UnsupportedTypeError, UploadRule, check_type, clean_name
from .http import csrf_ok, declared_length, json_error
from .messages import Message
from .metrics import refused
from .protocol import EventRequest, Refusal, _error, _page_and_session, _stale, run_event
from .storage import LocalStorage, Storage, UploadedFile, new_key
from .wire import PROTOCOL_VERSION

if TYPE_CHECKING:
    from .app import App
    from .runtime import PageRuntime
    from .session import Session

log = logging.getLogger("rational")

NO_STORE = {"Cache-Control": "no-store"}


class UploadTooLargeError(Exception):
    """The body went past the limit while it was being read."""


class Body:
    """A request body read in chunks, counted as it arrives: reading stops at ``cap`` bytes."""

    def __init__(self, source: AsyncIterator[bytes], cap: int) -> None:
        self._source = source
        self._cap = cap
        self._ahead = bytearray()
        self._done = False
        self.size = 0

    async def _next(self) -> bytes | None:
        try:
            chunk = await self._source.__anext__()
        except StopAsyncIteration:
            self._done = True
            return None
        self.size += len(chunk)
        if self.size > self._cap:
            raise UploadTooLargeError(self._cap)
        return chunk

    async def head(self, count: int) -> bytes:
        """The first ``count`` bytes (fewer if the body is shorter), without losing them for :meth:`chunks`."""
        while len(self._ahead) < count and not self._done:
            chunk = await self._next()
            if chunk is not None:
                self._ahead += chunk
        return bytes(self._ahead[:count])

    async def chunks(self) -> AsyncIterator[bytes]:
        """The whole body, from its first byte."""
        if self._ahead:
            first, self._ahead = bytes(self._ahead), bytearray()
            yield first
        while not self._done:
            chunk = await self._next()
            if chunk:
                yield chunk


def origin_ok(request: Request) -> bool:
    """False for a request that a page of another site sent (browsers say so in ``Origin``).

    A request without ``Origin`` is not a cross-site browser request; it still needs the CSRF token.
    """
    origin = request.headers.get("origin")
    if origin is None:
        return request.headers.get("sec-fetch-site", "same-origin") in ("same-origin", "none")
    try:
        return urlsplit(origin).netloc == request.headers.get("host")
    except ValueError:
        return False


async def handle_upload(app: App, request: Request) -> Response:
    """``POST /_rational/upload?page=&rev=&handler=&name=``: one file, as the raw body."""
    try:
        return await _receive(app, request)
    except ClientDisconnect:
        return Response(status_code=499)  # the browser went away: storage has dropped what it had


async def _receive(app: App, request: Request) -> Response:
    storage, query = app.storage, request.query_params
    page_id, handler = query.get("page", ""), query.get("handler", "")
    if storage is None or not page_id or not handler or not query.get("rev", "").isdecimal():
        return _error(400, "bad_request", "Malformed upload", Context(app, request))
    if not origin_ok(request):
        return _error(403, "origin", "Not this site's page", Context(app, request))
    rev = int(query["rev"])
    admitted = await _admit(app, request, page_id, handler, rev)
    if isinstance(admitted, Response):
        return admitted
    runtime, session, rule, ctx = admitted
    cap = min(rule.max_size or app.limits.max_upload_bytes, app.limits.max_upload_bytes)
    declared = declared_length(request)
    if declared > cap:
        return _too_large(cap, ctx)
    try:
        await _count(app, runtime, ctx, handler, min(declared or cap, cap))
    except TooManyRequests as e:
        return json_error(e.status, e.code, e.message, headers=e.headers, context=ctx, v=PROTOCOL_VERSION)
    body = Body(request.stream(), cap)
    try:
        stored = await _store(app, storage, request, body, rule, query.get("name", ""), ctx)
    except UploadTooLargeError:
        return _too_large(cap, ctx)
    except UnsupportedTypeError as e:
        return _error(415, "unsupported_type", e.args[0], ctx)  # args[0]: str() would drop its translation key
    if isinstance(stored, Response):
        return stored
    await _top_up(app, ctx, declared, body.size)
    event = EventRequest(v=PROTOCOL_VERSION, page=page_id, rev=rev, handler=handler, payload={"value": stored})

    async def discard() -> None:
        await _discard(storage, stored.key)

    return await run_event(app, request, runtime, session, event, ctx=ctx, limited=True, discard=discard)


async def _admit(
    app: App, request: Request, page_id: str, handler: str, rev: int
) -> tuple[PageRuntime, Session, UploadRule, Context] | Response:
    """The page, session and rule an upload may use: a page's own session with its CSRF token, a file input
    that the page rendered, and a page the browser still sees as it is."""
    found = await _page_and_session(app, request, page_id, rev=rev)
    if isinstance(found, Refusal):
        return found.response(Context(app, request))
    runtime, session = found
    if not csrf_ok(request, session):
        return _error(403, "csrf", Message("rw.error.csrf"), Context(app, request))
    rule = runtime.upload_rules.get(handler)
    if rule is None or handler not in runtime.handlers:
        return _error(409, "stale", Message("rw.upload.input_changed"), Context(app, request))
    if rev != runtime.revision:
        return _stale(runtime, Message("rw.event.changed_elsewhere"), Context(app, request))
    if not session.allow_event(app.limits.event_burst, app.limits.event_rate):
        refused(app, "events")
        return _error(429, "rate_limited", Message("rw.event.too_many"), Context(app, request))
    ctx = await app.context_for(request, session)
    denied = await access.refusal(ctx, runtime.auth)  # before a byte of the file is read
    if isinstance(denied, Forbidden):
        return _error(denied.status, denied.code, denied.message, ctx)
    if denied is not None:
        return _stale(runtime, Message("rw.event.sign_in"), ctx)
    app.pages.promote(runtime)
    return runtime, session, rule, ctx


async def _count(app: App, runtime: PageRuntime, ctx: Context, handler: str, cost: int) -> None:
    """Count the upload against the limits (``TooManyRequests`` past them), before its body is read.

    ``cost`` is the bytes it announces, or the most it may have if it announces none.
    """
    limits = app.limits
    if limits.upload_limit is not None:
        await app.limiter.hit("rational.uploads", limits.upload_limit, ctx)
    if limits.upload_quota_limit is not None:
        await app.limiter.hit("rational.upload_bytes", limits.upload_quota_limit, ctx, cost)
    await app.limiter.check(runtime.handlers[handler][1], ctx)  # the handler's @limit


async def _top_up(app: App, ctx: Context, declared: int, size: int) -> None:
    """A body longer than it announced pays for the difference: the next upload will notice."""
    quota = app.limits.upload_quota_limit
    if quota is not None and declared and size > declared:
        with contextlib.suppress(TooManyRequests):  # this file is stored already; the next one is refused
            await app.limiter.hit("rational.upload_bytes", quota, ctx, size - declared)


async def _store(
    app: App, storage: Storage, request: Request, body: Body, rule: UploadRule, raw_name: str, ctx: Context
) -> UploadedFile | Response:
    """Check the file's type against its first bytes, store it, and describe it. A failure removes it again."""
    head = await body.head(HEAD_BYTES)
    content_type = check_type(request.headers.get("content-type"), head, rule.types)
    name, key = clean_name(raw_name), new_key()
    try:
        size = await storage.put(key, body.chunks(), content_type=content_type, name=name)
        return UploadedFile(name=name, content_type=content_type, size=size, key=key, url=storage.url(key))
    except BaseException as exc:
        await _discard(storage, key)
        if not isinstance(exc, Exception) or isinstance(exc, (UploadTooLargeError, ClientDisconnect)):
            raise
        await app.report_error(exc, "upload", "could not store an uploaded file", request=request)
        return _error(500, "storage", Message("rw.upload.not_stored"), ctx)


async def _discard(storage: Storage, key: str) -> None:
    """Remove a stored file that nothing took, even if the request is being cancelled; failures are logged."""
    with anyio.CancelScope(shield=True):
        try:
            await storage.delete(key)
        except Exception:
            log.exception("could not remove the uploaded file %s", key)


def _too_large(cap: int, ctx: Context) -> Response:
    return _error(413, "too_large", Message("rw.upload.too_large", size=_size(cap)), ctx)


def _size(count: int) -> str:
    for unit, step in (("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10)):
        if count >= step:
            return f"{count / step:.1f} {unit}".replace(".0 ", " ")
    return f"{count} bytes"


async def handle_download(app: App, token: str) -> Response:
    """``GET /_rational/files/{token}``: a stored file, for the holder of a link that has not expired."""
    storage = app.storage
    if not isinstance(storage, LocalStorage):
        return Response(status_code=404, headers=NO_STORE)
    key = storage.key_for(token)
    try:
        if key is None:
            raise FileNotFoundError(token)
        path, meta = storage.locate(key)
    except (FileNotFoundError, ValueError):
        return Response(status_code=404, headers=NO_STORE)
    headers = storage.headers(meta)
    return FileResponse(path, media_type=headers.pop("Content-Type"), headers=headers)
