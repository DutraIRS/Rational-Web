"""The framework's own routes: the browser runtime, events and push streams, the CSRF token, the API docs,
the development tools, and the error handlers."""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from fastapi import Request, Response, WebSocket
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import stylebuilder
from .apidocs import swagger_html
from .context import Context
from .dev import BOOT_PATH, DEV_SCRIPT_PATH, INSPECT_PATH, STYLE_FORM_PATH, STYLE_PATH, STYLE_SCRIPT_PATH
from .devtools import snapshot
from .http import READS, base_path
from .messages import Message
from .pages import error_page
from .protocol import handle_event, handle_stream, handle_websocket
from .storage import FILES_PATH, LocalStorage
from .uploads import handle_download, handle_upload
from .wire import CSRF_PATH, EVENT_PATH, STREAM_PATH, UPLOAD_PATH, WS_PATH

if TYPE_CHECKING:
    from .app import App

log = logging.getLogger("rational")

IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}
NO_STORE = {"Cache-Control": "no-store"}

Endpoint = Callable[..., Awaitable[Response]]


def install(app: App) -> None:
    """Add the framework's routes and error handlers to ``app.fastapi``."""
    get, post, stream = list(READS), ["POST"], ["GET"]  # a HEAD would open a stream that nobody reads
    page_routes: list[tuple[str, Endpoint, list[str]]] = [
        ("/_rational/runtime.js", asset(app.runtime_js, "text/javascript"), get),
        ("/_rational/islands.js", asset(app.islands_js, "text/javascript"), get),
        ("/_rational/c/{name}", _client_script(app), get),
        ("/_rational/theme.css", asset(app.theme_css, "text/css"), get),
        (CSRF_PATH, _csrf(app), get),
        (EVENT_PATH, _event(app), post),
        (STREAM_PATH, _stream(app), stream),
        *([(UPLOAD_PATH, _upload(app), post)] if app.storage is not None else []),
    ]
    routes: list[tuple[str, Endpoint, list[str]]] = [
        *([(f"{app.api_prefix}/docs", _api_docs(app), get)] if app.api_docs else []),
        *([(f"{FILES_PATH}/{{token}}", _download(app), get)] if isinstance(app.storage, LocalStorage) else []),
        *([] if app.api_only else page_routes),
        (DEV_SCRIPT_PATH, _dev_script(app, app.dev_js), get),
        (STYLE_SCRIPT_PATH, _dev_script(app, app.stylebuilder_js), get),
        (BOOT_PATH, _dev_boot(app), get),
        (INSPECT_PATH, _dev_inspect(app), get),
        (STYLE_FORM_PATH, _dev_style_form(app), get),
        (STYLE_PATH, _dev_style(app), get),
    ]
    for path, endpoint, methods in routes:
        app.fastapi.add_api_route(path, endpoint, methods=methods, include_in_schema=False)
    app.health.install()
    if app.websocket:
        app.fastapi.add_api_websocket_route(WS_PATH, websocket_endpoint(app))
    app.fastapi.add_exception_handler(StarletteHTTPException, _http_error(app))  # type: ignore[arg-type]
    app.fastapi.add_exception_handler(Exception, _server_error(app))


def asset(content: str, media_type: str) -> Endpoint:
    """An endpoint that serves ``content``, cached for good (its URL carries a digest of it)."""

    async def serve() -> Response:
        return Response(content, media_type=media_type, headers=IMMUTABLE)

    return serve


def websocket_endpoint(app: App) -> Callable[[WebSocket], Awaitable[None]]:
    """``/_rational/ws``: a page's push stream over a WebSocket (``App(websocket=True)``)."""

    async def ws(websocket: WebSocket) -> None:
        await handle_websocket(app, websocket)

    return ws


def _event(app: App) -> Endpoint:
    async def event(request: Request) -> Response:
        return await handle_event(app, request)

    return event


def _stream(app: App) -> Endpoint:
    async def stream(request: Request) -> Response:
        return await handle_stream(app, request)

    return stream


def _upload(app: App) -> Endpoint:
    async def upload(request: Request) -> Response:
        return await handle_upload(app, request)

    return upload


def _download(app: App) -> Endpoint:
    async def download(token: str) -> Response:
        return await handle_download(app, token)

    return download


def _csrf(app: App) -> Endpoint:
    async def csrf(request: Request) -> Response:
        """This visitor's CSRF token, for client components on cached pages (which hold none).

        Other sites cannot read it: framework routes send no CORS headers. ``null`` without a
        session, when no token is needed.
        """
        session = await app.load_session(request)
        return JSONResponse({"csrf": session.csrf if session is not None else None}, headers=NO_STORE)

    return csrf


def _client_script(app: App) -> Endpoint:
    async def client_script(name: str) -> Response:
        module = app.client.file(name)
        if module is None:  # no-store: during a rolling deploy, another server may have it
            return Response(status_code=404, headers=NO_STORE)
        return Response(module.js, media_type="text/javascript", headers=IMMUTABLE)

    return client_script


def _api_docs(app: App) -> Endpoint:
    async def api_docs(request: Request) -> Response:
        session = (await app.context_for(request)).peek_session()
        html = swagger_html(
            title=app.title,
            openapi_url=f"{base_path(request)}{app.api_prefix}/openapi.json",
            csrf=session.csrf if session else None,
        )
        return HTMLResponse(html, headers=NO_STORE)

    return api_docs


def _dev_script(app: App, script: str) -> Endpoint:
    async def dev_script() -> Response:
        if not app.debug:
            return Response(status_code=404)
        return Response(script, media_type="text/javascript", headers=NO_STORE)

    return dev_script


def _dev_boot(app: App) -> Endpoint:
    async def dev_boot() -> Response:
        if not app.debug:
            return Response(status_code=404)
        return PlainTextResponse(app.boot_id, headers=NO_STORE)

    return dev_boot


def _dev_inspect(app: App) -> Endpoint:
    async def dev_inspect(request: Request) -> Response:
        """The devtools panel's view of a page: its components, their state and handlers (debug only)."""
        runtime = app.pages.get(request.query_params.get("page")) if app.debug else None
        if runtime is None:
            return Response(status_code=404, headers=NO_STORE)
        return JSONResponse(snapshot(runtime), headers=NO_STORE)

    return dev_inspect


def _dev_style_form(app: App) -> Endpoint:
    async def dev_style_form() -> Response:
        """The options that the style builder shows (debug only)."""
        if not app.debug:
            return Response(status_code=404, headers=NO_STORE)
        return JSONResponse(stylebuilder.form(app.compiler), headers=NO_STORE)

    return dev_style_form


def _dev_style(app: App) -> Endpoint:
    async def dev_style(request: Request) -> Response:
        """A style with the changes made in the style builder: its CSS and its Python code (debug only)."""
        if not app.debug:
            return Response(status_code=404, headers=NO_STORE)
        query = request.query_params
        try:
            changes = json.loads(query.get("changes", "{}"))
            when = [step for step in query.get("when", "").split(".") if step]
            return JSONResponse(
                stylebuilder.answer(app.compiler, query.get("class", ""), changes, when), headers=NO_STORE
            )
        except stylebuilder.OptionError as e:
            error = {"path": e.path, "message": str(e)}
        except (ValueError, AttributeError):  # no JSON, or no JSON object
            error = {"path": [], "message": "changes is not a JSON object"}
        return JSONResponse({"error": error}, headers=NO_STORE)  # no 4xx: browsers log each of those as an error

    return dev_style


def _http_error(app: App) -> Callable[[Request, StarletteHTTPException], Awaitable[Response]]:
    async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
        wants_html = "text/html" in request.headers.get("accept", "")
        if wants_html and request.method in READS and not request.url.path.startswith("/_rational/"):
            message = Message("rw.page.not_found") if exc.status_code == 404 else str(exc.detail)
            return await error_page(app, request, exc.status_code, message)
        return await http_exception_handler(request, exc)

    return http_error


def _server_error(app: App) -> Callable[[Request, Exception], Awaitable[Response]]:
    async def server_error(request: Request, exc: Exception) -> Response:
        ctx: Any = getattr(request.state, "rational_context", None)
        context = ctx if isinstance(ctx, Context) else None
        await app.report_error(exc, "page", "unhandled request error", request=request, context=context)
        text = (context or Context(app, request)).localize(Message("rw.error.server"))
        if app.error_page is not None:  # the site's own 500 page, in its layout; the plain text below is the fallback
            try:
                return await error_page(app, request, 500, str(text))
            except Exception:  # whatever goes wrong now, the visitor still gets an answer
                log.exception("could not render the app's error page for an unhandled exception")
        response = PlainTextResponse(str(text), status_code=500)
        if context is not None:
            await app.finish(request, response, context)
        return response

    return server_error
