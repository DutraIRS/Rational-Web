"""The browser <-> server protocol (v1): events over HTTP POST, patches pushed over SSE or a WebSocket.

Event request: ``{v, page, rev, handler, payload}`` + ``X-RW-CSRF`` header + session cookie.
Event reply: ``{v, rev, seq, patches, css: [rule], actions: [...], load?, error?, csrf?, css_reset?}``
where a patch is ``{op: "morph", id, html}`` or ``{op: "edit", id, edits}``. A pushed batch is the same
without ``rev``. With ``css_reset`` the browser first drops the rules earlier batches gave it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ValidationError
from starlette.requests import HTTPConnection
from starlette.types import Receive, Scope, Send

from . import access, dev
from .concurrency import cancel_and_wait
from .context import Context
from .errors import Forbidden, InvalidInput, RationalError, Redirect
from .http import csrf_ok, declared_length, json_error, parse_json, same_origin
from .messages import Message
from .metrics import refused
from .runtime import PageRuntime, StaleHandlerError
from .wire import POLICY_VIOLATION, PROTOCOL_VERSION, SERVICE_RESTART, STREAM_KEEPALIVE_SECONDS, TRY_AGAIN_LATER

if TYPE_CHECKING:
    from .app import App
    from .component import Component
    from .push import Batch, Queue
    from .session import Session

log = logging.getLogger("rational")

# Attributes the runtime itself keeps on a component: never the data a handler changed.
_FRAMEWORK_ATTRS = frozenset({"children", "key", "style", "cid", "path"})


def _plain_attributes(component: Component) -> dict[str, Any]:
    """The component's own plain attributes and their values: not ``State``, not the framework's.

    ``State`` values live in ``_rw_state`` and are tracked; these are the ones a handler may change
    without the runtime noticing.
    """
    return {
        name: value
        for name, value in vars(component).items()
        if not name.startswith("_rw_") and name not in _FRAMEWORK_ATTRS
    }


def _warn_about_silent_changes(
    app: App,
    runtime: PageRuntime,
    owner: Component | None,
    before: dict[str, Any],
    handler: str,
    patches: list[dict[str, Any]],
    error: dict[str, Any] | None,
) -> None:
    """In ``--dev``, say it out loud when a handler changed plain attributes and nothing was redrawn.

    Only ``State`` changes are tracked, so data kept outside one (a database read held in a plain
    attribute) silently leaves the page stale. Nothing is reported in production, a handler that
    answered with an error is never suspected, and one that drew something (a ``State`` changed, or
    it called ``self.refresh()``) has nothing to explain.
    """
    if not app.debug or error is not None or patches or runtime.dirty or owner is None:
        return
    after = _plain_attributes(owner)
    changed = sorted(name for name in set(before) | set(after) if before.get(name) is not after.get(name))
    if not changed:
        return
    names = ", ".join(repr(name) for name in changed)
    log.warning(
        "%s changed %s, but nothing was redrawn: render reads no State that changed. "
        "Keep the data in a State, or call self.refresh().",
        handler,
        names,
    )


class EventRequest(BaseModel):
    """The JSON body of a browser event: ``v`` (protocol version), ``page``, ``rev``, ``handler``, ``payload``."""

    v: int
    page: str
    rev: int = 0
    handler: str
    payload: dict[str, Any] = {}


@dataclass(frozen=True, slots=True)
class Refusal:
    """Why a request may not act on a page: its HTTP status and error, and the WebSocket close code."""

    status: int
    code: str
    message: str
    close_code: int = POLICY_VIOLATION

    def response(self, context: Context) -> JSONResponse:
        """The JSON error response for this refusal."""
        return _error(self.status, self.code, self.message, context)


def _error(status: int, code: str, message: str, context: Context) -> JSONResponse:
    return json_error(status, code, message, context=context, v=PROTOCOL_VERSION)


def _stale(runtime: PageRuntime, message: str, context: Context) -> JSONResponse:
    """409: the browser's view of the page is out of date; it reloads."""
    return JSONResponse(
        {
            "v": PROTOCOL_VERSION,
            "rev": runtime.revision,
            "patches": [],
            "css": [],
            "actions": [{"op": "reload"}],
            "error": context.localize({"code": "stale_revision", "message": message}),
        },
        status_code=409,
        headers={"Cache-Control": "no-store"},
    )


async def _page_and_session(
    app: App, conn: HTTPConnection, page_id: str | None, *, rev: int | None = None
) -> tuple[PageRuntime, Session] | Refusal:
    """The page ``page_id`` and its session, which the connection's cookie must name.

    An HTTP request rebuilds the page from its snapshot if this process does not hold it. A WebSocket
    handshake does not: it is refused, and the browser falls back to server-sent events, which do.
    """
    if isinstance(conn, Request):
        runtime = await app.page_for(conn, page_id, rev=rev)
    else:
        runtime = app.pages.get(page_id)
    if runtime is None:
        return Refusal(410, "expired", Message("rw.event.expired"))
    session = await app.load_session(conn)
    if session is None or session is not runtime.session:
        return Refusal(403, "session", Message("rw.event.session_mismatch"))
    return runtime, session


async def _failure(
    app: App, runtime: PageRuntime, exc: Exception, request: Request, ctx: Context, handler: str
) -> tuple[dict[str, Any] | None, int]:
    """What the browser hears about an exception from a handler or a re-render: its error and status."""
    if isinstance(exc, Redirect):
        runtime.add_action({"op": "navigate", "url": exc.url})
        return None, 200
    if isinstance(exc, StaleHandlerError):
        runtime.resend()  # unknown handler: the browser is out of sync, so it gets the whole page
        return ctx.localize(exc.to_json()), 200
    if isinstance(exc, InvalidInput):
        return ctx.localize(exc.to_json()), 200  # an expected outcome of user input, not a failed request
    if isinstance(exc, RationalError):
        return ctx.localize(exc.to_json()), exc.status
    await app.report_error(
        exc, "event", f"error in event handler {handler}", request=request, context=ctx, handler=handler
    )
    error: dict[str, Any] = ctx.localize({"code": "internal", "message": Message("rw.error.internal")})
    if app.debug:
        error.update(message=f"{type(exc).__name__}: {exc}", debug=dev.describe(exc))
    return error, 500


async def handle_event(app: App, request: Request) -> Response:
    """Serve a browser event: check it, run its handler and answer with the page's changes, or a JSON error."""
    event = await _read_event(app, request)
    if isinstance(event, Response):
        return event
    admitted = await _admit(app, request, event)
    if isinstance(admitted, Response):
        return admitted
    runtime, session = admitted
    return await run_event(app, request, runtime, session, event)


async def run_event(
    app: App,
    request: Request,
    runtime: PageRuntime,
    session: Session,
    event: EventRequest,
    *,
    ctx: Context | None = None,
    limited: bool = False,
    discard: Callable[[], Awaitable[None]] | None = None,
) -> Response:
    """Run an admitted event under the page's locks and answer with its patches.

    ``limited``: the handler's ``@limit`` was counted already. ``discard`` is awaited if the handler did
    not complete (an error, a stale page, an exception): an upload uses it to delete the file that no
    handler took.
    """
    ctx = await app.context_for(request, session) if ctx is None else ctx
    try:
        response, completed = await _locked_event(app, request, runtime, ctx, event, limited)
    except BaseException:
        if discard is not None:
            await discard()
        raise
    finally:
        ctx.release_request()  # the page view keeps this context until its next event, not the request's body
    if not completed and discard is not None:
        await discard()
    return response


async def _locked_event(
    app: App, request: Request, runtime: PageRuntime, ctx: Context, event: EventRequest, limited: bool
) -> tuple[Response, bool]:
    """The reply to the event, and whether its handler ran to the end."""
    denied = await access.refusal(ctx, runtime.auth)  # on every event: a role may be gone since the page opened
    if isinstance(denied, Forbidden):
        return _error(denied.status, denied.code, denied.message, ctx), False
    if denied is not None:
        return _stale(runtime, Message("rw.event.sign_in"), ctx), False  # the reload leads to the login page
    async with app.session_lock(ctx), runtime.lock:
        if event.rev != runtime.revision:
            return _stale(runtime, Message("rw.event.changed_elsewhere"), ctx), False
        runtime.context = ctx
        return await _handle(app, runtime, event, request, ctx, limited)


async def _handle(
    app: App, runtime: PageRuntime, event: EventRequest, request: Request, ctx: Context, limited: bool
) -> tuple[Response, bool]:
    """Run the event's handler on its page: the reply with what changed, and whether the handler ran to the end."""
    runtime.refresh_session_state()
    handler = runtime.handlers.get(runtime.handlers.find(event.handler) or "")
    owner = handler.component if handler is not None else None
    before = _plain_attributes(owner) if app.debug and owner is not None else {}
    error, status = await _dispatch(app, runtime, event, request, ctx, limited)
    patches: list[dict[str, Any]] = []
    try:
        patches = await runtime.flush()
    except Exception as e:  # noqa: BLE001 - a re-render failed: the page stays usable; the next event resends it
        runtime.resend()
        failure = await _failure(app, runtime, e, request, ctx, event.handler)
        if failure[0] is not None:
            error, status = failure
    handler_name = getattr(handler and handler.call, "__qualname__", event.handler)
    _warn_about_silent_changes(app, runtime, owner, before, handler_name, patches, error)
    response = await _reply(app, runtime, ctx, patches, error, status)
    await app.finish(request, response, ctx)
    return response, error is None and response.status_code == 200


async def _read_event(app: App, request: Request) -> EventRequest | Response:
    """The event in the request body, or the error that answers a body that is not one."""
    limit = app.limits.max_event_bytes
    if declared_length(request) > limit or len(body := await request.body()) > limit:
        return _error(413, "too_large", Message("rw.event.too_large"), Context(app, request))
    try:
        event = EventRequest.model_validate(parse_json(body))
    except (ValueError, ValidationError):
        return _error(400, "bad_request", "Malformed event", Context(app, request))
    if event.v != PROTOCOL_VERSION:
        return _error(410, "version", Message("rw.event.out_of_date"), Context(app, request))
    return event


async def _admit(app: App, request: Request, event: EventRequest) -> tuple[PageRuntime, Session] | Response:
    """The page and session an event may act on: the page's own session, with its CSRF token, within its rate."""
    found = await _page_and_session(app, request, event.page, rev=event.rev)
    if isinstance(found, Refusal):
        return found.response(Context(app, request))
    runtime, session = found
    if not csrf_ok(request, session):
        return _error(403, "csrf", Message("rw.error.csrf"), Context(app, request))
    if not session.allow_event(app.limits.event_burst, app.limits.event_rate):
        refused(app, "events")
        return _error(429, "rate_limited", Message("rw.event.too_many"), Context(app, request))
    app.pages.promote(runtime)  # the browser kept the cookie: no longer a first-time visitor's page
    return runtime, session


async def _dispatch(
    app: App, runtime: PageRuntime, event: EventRequest, request: Request, ctx: Context, limited: bool = False
) -> tuple[dict[str, Any] | None, int]:
    """Run the handler, traced and logged; the error the browser hears about, if any, and the status."""
    error: dict[str, Any] | None = None
    status = 200
    started = time.perf_counter()
    with app.logging.span("rational.event.dispatch", {"event.handler": event.handler, "page.id": event.page}) as span:
        try:
            await runtime.dispatch(event.handler, event.payload, limited=limited)
        except Exception as e:  # noqa: BLE001 - the browser and the error hooks hear of it
            error, status = await _failure(app, runtime, e, request, ctx, event.handler)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            app.logging.finish_span(
                span, **{"rational.event.duration_ms": duration_ms, "rational.event.status_code": status}
            )
            app.logging.record(
                "event.dispatch.completed",
                level=logging.WARNING if status >= 500 else logging.INFO,
                handler=event.handler,
                page_id=event.page,
                duration_ms=duration_ms,
                status_code=status,
                error_code=error.get("code") if error else None,
            )
    return error, status


async def _reply(
    app: App,
    runtime: PageRuntime,
    ctx: Context,
    patches: list[dict[str, Any]],
    error: dict[str, Any] | None,
    status: int,
) -> Response:
    """Advance the page's revision and answer with its patches (or a reload, if another worker got there first)."""
    stored_revision = runtime.revision
    runtime.revision += 1
    runtime.seq += 1
    if app.resume is not None and not await app.resume.advance(runtime, expect_revision=stored_revision):
        return _stale(runtime, Message("rw.event.changed_on_server"), ctx)
    payload = {**runtime.batch(patches), "rev": runtime.revision}
    if error is not None:
        payload["error"] = error
    if await app.commit_session(ctx):
        payload["csrf"] = ctx.session.csrf
    return JSONResponse(payload, status_code=status, headers={"Cache-Control": "no-store"})


async def _admit_stream(app: App, conn: HTTPConnection) -> PageRuntime | Refusal:
    """The page a push stream (server-sent events or a WebSocket) may follow."""
    found = await _page_and_session(app, conn, conn.query_params.get("page"))
    if isinstance(found, Refusal):
        return found
    runtime, session = found
    denied = await access.refusal(await app.context_for(conn, session), runtime.auth)
    if isinstance(denied, Forbidden):
        return Refusal(denied.status, denied.code, denied.message)
    if denied is not None:
        return Refusal(403, "session", Message("rw.event.sign_in"))
    app.pages.promote(runtime)  # the browser kept the session cookie, as with an event
    if app.resume is not None:
        await app.resume.keep(runtime)
    if app.stopping:  # the browser tries again a little later, and reaches the next process
        return Refusal(503, "stopping", Message("rw.event.restarting"), SERVICE_RESTART)
    return runtime


async def handle_stream(app: App, request: Request) -> Response:
    """``GET /_rational/stream?page=ID``: server-sent events carrying patches pushed by background tasks."""
    runtime = await _admit_stream(app, request)
    if isinstance(runtime, Refusal):
        return runtime.response(Context(app, request))
    queue = runtime.push.subscribe()
    if queue is None:
        return _error(429, "too_many_streams", "Too many open streams for this page", Context(app, request))
    return _PushStream(app, request, runtime, queue)


async def _still_allowed(app: App, conn: HTTPConnection, runtime: PageRuntime) -> bool:
    """Is the page's visitor still allowed to follow it? A sign-out or a removed role ends the stream."""
    if runtime.auth is None:
        return True
    session = await app.load_session(conn)
    if session is None or session is not runtime.session:
        return False
    return await access.refusal(await app.context_for(conn, session), runtime.auth) is None


async def _batches(
    app: App, conn: HTTPConnection, runtime: PageRuntime, queue: Queue
) -> AsyncGenerator[Batch | None, None]:
    """What an open stream sends: each batch of patches, and ``None`` when it has been quiet for a while.

    It ends with the page, or when the visitor may no longer follow it. That is asked every
    ``STREAM_KEEPALIVE_SECONDS`` and whenever the session changed, *however busy the stream is*: a page that
    updates every second must not outlive a sign-out. The same moment keeps the page view alive, which a
    visitor who only watches never does with an event.
    """
    session = runtime.session
    seen = session.revision if session is not None else 0
    due = time.monotonic() + STREAM_KEEPALIVE_SECONDS
    while True:
        quiet = False
        batch: Batch | None = None
        try:
            batch = await asyncio.wait_for(queue.get(), max(0.0, due - time.monotonic()))
        except TimeoutError:
            quiet = True
        if batch is None and not quiet:
            return  # the page is gone, or the server is stopping
        changed = runtime.auth is not None and session is not None and session.revision != seen
        if changed or time.monotonic() >= due:
            app.pages.get(runtime.id)
            if not await _still_allowed(app, conn, runtime):
                return
            seen = session.revision if session is not None else 0
            due = time.monotonic() + STREAM_KEEPALIVE_SECONDS
        yield batch


class _PushStream(StreamingResponse):
    """Server-sent events: a page's batches for as long as the browser listens."""

    def __init__(self, app: App, request: Request, runtime: PageRuntime, queue: Queue) -> None:
        self.runtime = runtime
        self.queue = queue
        super().__init__(
            self._events(app, request),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    async def _events(self, app: App, request: Request) -> AsyncGenerator[str, None]:
        yield self._frame({"hello": self.runtime.seq})
        async for batch in _batches(app, request, self.runtime, self.queue):
            yield ": keepalive\n\n" if batch is None else self._frame(batch)

    @staticmethod
    def _frame(data: dict[str, Any]) -> str:
        return f"data: {json.dumps(data, separators=(',', ':'))}\n\n"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Send the stream. The place it takes on the page is free again even if the browser left at once,
        before the first event was asked for."""
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.runtime.push.unsubscribe(self.queue)


async def handle_websocket(app: App, websocket: WebSocket) -> None:
    """``/_rational/ws?page=ID``: the push stream over a WebSocket. Events still travel over POST."""
    if same_origin(websocket):
        runtime = await _admit_stream(app, websocket)
    else:
        runtime = Refusal(403, "origin", "Not this site's page")
    if isinstance(runtime, Refusal):
        await _close(websocket, runtime.close_code)
        return
    queue = runtime.push.subscribe()
    if queue is None:
        await _close(websocket, TRY_AGAIN_LATER)
        return
    try:
        try:
            await websocket.accept()
        except OSError:  # the browser left while it was being let in
            return
        await _forward(app, websocket, runtime, queue)
    finally:
        runtime.push.unsubscribe(queue)
        await _close(websocket)


async def _close(websocket: WebSocket, code: int = 1000) -> None:
    """Close the socket, unless the browser has already gone."""
    with contextlib.suppress(WebSocketDisconnect, OSError, RuntimeError):
        await websocket.close(code=code)


async def _forward(app: App, websocket: WebSocket, runtime: PageRuntime, queue: Queue) -> None:
    """Send each batch of patches until the page ends or the browser goes away."""

    async def watch_disconnect() -> None:
        with contextlib.suppress(Exception):  # a close, or a frame nobody should have sent: the end either way
            while True:
                await websocket.receive_text()  # clients send nothing; this only notices the close

    async def send_batches() -> None:
        with contextlib.suppress(WebSocketDisconnect, RuntimeError):
            await websocket.send_json({"hello": runtime.seq})
            async for batch in _batches(app, websocket, runtime, queue):
                if batch is not None:  # the server's own pings keep a quiet socket open
                    await websocket.send_json(batch)

    watcher, sender = asyncio.create_task(watch_disconnect()), asyncio.create_task(send_batches())
    try:
        await asyncio.wait({watcher, sender}, return_when=asyncio.FIRST_COMPLETED)
        if sender.done():
            sender.result()  # an error in it (the session store is down, say) is this connection's
    finally:
        await cancel_and_wait({watcher, sender})
