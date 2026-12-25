"""Serving ``Page`` classes as server-rendered HTML documents."""

from __future__ import annotations

import inspect
import logging
import re
import secrets
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote, urlencode

from fastapi import Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import TypeAdapter, ValidationError

from . import access, dev
from .component import Page
from .concurrency import maybe_await
from .context import Context
from .devstate import carry_over
from .document import render_document
from .errors import Forbidden, RationalError, Redirect
from .http import base_path, cache_control, from_a_visitor, redirect_response, request_target
from .messages import Message, browser_strings, translation_bundle
from .rendering.html import escape_attr, escape_text, to_html
from .rendering.nodes import with_base
from .resume import UNUSED_TTL
from .runtime import PageRuntime
from .state import StateMismatch
from .styling.compiler import StyleSheet
from .typehints import annotations_of
from .wire import EVENT_PATH, PROTOCOL_VERSION, STREAM_PATH, UPLOAD_PATH, WS_PATH

log = logging.getLogger("rational")

if TYPE_CHECKING:
    from .access import Auth
    from .app import App

PATH_PARAM = re.compile(r"{(\w+)(?::(\w+))?}")

PathValues = Iterable[Mapping[str, Any]]


def _path_types(page: type[Page], params: list[str]) -> dict[str, Any]:
    """The annotated type of each path parameter, ``Annotated`` constraints included (``str`` if it has none).

    A path parameter is never left unvalidated: one whose type cannot be resolved is an error, even when
    other annotations of the page exist only for type checkers.
    """
    props = [name for name in params if name in page._rw_props]  # not {lang}, which may set the language instead
    types = annotations_of(page, props, owner=page.__name__, kind="path parameter", default=str)
    return {name: types.get(name, str) for name in params}


@dataclass
class PageRoute:
    """The GET (and HEAD) endpoint for one ``Page`` class."""

    app: App
    path: str
    page: type[Page]
    title: str | None = None
    auth: Auth | None = None
    paths: PathValues | Callable[[], PathValues | Awaitable[PathValues]] | None = None  # parameter values to export
    adapters: dict[str, TypeAdapter[Any]] = field(init=False)

    def __post_init__(self) -> None:
        params = [m.group(1) for m in PATH_PARAM.finditer(self.path)]
        # A {lang} parameter may instead set the page's language (/{lang}/docs/faq.html).
        clashes = [p for p in params if p in self.page._rw_reserved and p != "lang"]
        if clashes:
            raise TypeError(f"{self.path}: rename path parameter(s) {clashes}, which mean something else on a Page")
        missing = [p for p in params if p not in self.page._rw_props and p != "lang"]
        if missing:
            raise TypeError(f"{self.page.__name__} must declare path parameter(s) {missing} as annotated props")
        self.adapters = {p: TypeAdapter(annotation) for p, annotation in _path_types(self.page, params).items()}
        self.auth = self.page.auth if self.auth is None else self.auth
        access.needs(self.auth)  # a mistake such as auth="admin" fails when the page is declared
        if self.paths is not None and not callable(self.paths) and not inspect.isawaitable(self.paths):
            self.paths = list(self.paths)  # a generator could be read only once

    def url(self, **params: Any) -> str:
        """The URL for these parameter values, percent-encoded (``/`` only stays in ``{name:path}``)."""

        def value(match: re.Match[str]) -> str:
            return quote(str(params[match.group(1)]), safe="/" if match.group(2) == "path" else "")

        return PATH_PARAM.sub(value, self.path)

    async def urls(self) -> list[str]:
        """Every URL to export: the path itself, or one per entry of ``paths`` (an async ``paths`` is awaited)."""
        if not self.adapters:
            return [self.path]
        values = self.paths() if callable(self.paths) else self.paths or ()
        urls = []
        for params in await maybe_await(values):
            if set(params) != set(self.adapters):
                raise ValueError(
                    f"{self.path}: paths entries need exactly {sorted(self.adapters)}, got {sorted(params)}"
                )
            urls.append(self.url(**params))
        return urls

    def build(self, params: Mapping[str, Any]) -> Page:
        """A page for these path parameters (raises ``ValidationError`` for values of the wrong type)."""
        props = {name: a.validate_python(params[name]) for name, a in self.adapters.items()}
        lang = props.pop("lang", None) if "lang" not in self.page._rw_props else None
        page = self.page(**props)
        if lang is not None:
            page.lang = lang
        return page

    async def __call__(self, request: Request) -> Response:
        """Serve the page for this request, holding the session's lock while it is built."""
        app = self.app
        ctx = await app.context_for(request)
        try:
            async with app.session_lock(ctx):
                return await self._serve(request, ctx)
        finally:
            ctx.release_request()  # a page view keeps this context: not the server's connection with it

    async def _serve(self, request: Request, ctx: Context) -> Response:
        app = self.app
        try:
            page = self.build(request.path_params)
        except ValidationError:
            return await self._finish(request, ctx, await error_page(app, request, 404, Message("rw.page.not_found")))
        refusal = await self._refusal(request, ctx)
        if refusal is not None:
            return await self._finish(request, ctx, refusal)
        runtime = self._runtime(page, request, ctx)
        try:
            try:
                runtime, root = await self._render_first(runtime, request)
            except Exception as e:  # noqa: BLE001 - an error page, and the error hooks hear of it
                return await self._finish(request, ctx, await self._render_failure(request, e))
            return await self._respond(runtime, root, request, ctx)
        finally:
            if not runtime.served:
                runtime.dispose()  # nothing can reach this page again: a static one, or a failed render

    def _runtime(self, page: Page, request: Request, ctx: Context) -> PageRuntime:
        runtime = PageRuntime(page, ctx, StyleSheet(self.app.compiler))
        runtime.base = base_path(request)
        runtime.origin = (self.path, {k: str(v) for k, v in request.path_params.items()})
        runtime.auth = self.auth
        return runtime

    async def _render_first(self, runtime: PageRuntime, request: Request) -> tuple[PageRuntime, Any]:
        """Render a new page view. After a hot reload in ``--dev``, with the state of the page view it replaces
        (see :mod:`rational.devstate`); with fresh state if the new code no longer fits it."""
        if not await carry_over(self.app, runtime, request):
            return runtime, await self._render(runtime, request)
        try:
            root = await self._render(runtime, request)
        except StateMismatch as e:
            log.info("the page's state does not fit the changed code, so it starts afresh: %s", e)
            runtime.dispose()
            fresh = self._runtime(self.build(request.path_params), request, runtime.context)
            try:
                return fresh, await self._render(fresh, request)
            except BaseException:
                fresh.dispose()
                raise
        runtime.restore, runtime.resuming = {}, False
        return runtime, root

    async def _finish(self, request: Request, ctx: Context, response: Response) -> Response:
        await self.app.finish(request, response, ctx)
        return response

    async def _refusal(self, request: Request, ctx: Context) -> Response | None:
        """What answers instead of the page: a rate limit, or a visitor who must sign in first."""
        app = self.app
        try:
            await app.limiter.check(self.page, ctx)
        except RationalError as e:
            return await error_page(app, request, e.status, e.message, e.headers)
        error = await access.refusal(ctx, self.auth)
        if error is None:
            return None
        if isinstance(error, Forbidden):  # signed in, but not for this page: nothing says what is here
            return await error_page(app, request, error.status, error.message)
        if app.login_path:
            target = urlencode({"next": request_target(request)}, safe="/")
            return RedirectResponse(f"{base_path(request)}{app.login_path}?{target}", status_code=303)
        return await error_page(app, request, 401, Message("rw.page.sign_in_required"))

    async def _render_failure(self, request: Request, exc: Exception) -> Response:
        """The answer to an exception raised while rendering; re-raises one the app does not expect."""
        if isinstance(exc, Redirect):
            return redirect_response(request, exc)
        if isinstance(exc, RationalError):
            return await error_page(self.app, request, exc.status, exc.message, exc.headers)
        if self.app.debug:
            return dev.error_page(request, exc)
        raise exc

    async def _render(self, runtime: PageRuntime, request: Request) -> Any:
        logs, page = self.app.logging, type(runtime.page).__name__
        with logs.span("rational.page.render", {"page.name": page, "url.path": request.url.path}) as span:
            started = time.perf_counter()
            try:
                return await runtime.render_page()
            finally:
                duration_ms = (time.perf_counter() - started) * 1000
                slow = duration_ms >= logs.slow_render_threshold_ms
                logs.finish_span(span, **{"rational.render.duration_ms": duration_ms, "rational.render.slow": slow})
                if slow:
                    logs.record(
                        "page.render.slow",
                        level=logging.WARNING,
                        page=page,
                        path=request.url.path,
                        duration_ms=duration_ms,
                        threshold_ms=logs.slow_render_threshold_ms,
                    )

    def _manifest(self, runtime: PageRuntime, ctx: Context, base: str) -> dict[str, Any] | None:
        """What the browser runtime needs for this page; ``None`` if the page does not need the runtime."""
        app = self.app
        shared: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "nav": app.client_nav,
            "transitions": app.view_transitions,
            "base": base,
            "api": base + app.api_prefix,
            "debug": app.debug,
        }
        if translated := browser_strings(ctx):
            shared["msg"] = translated  # the runtime's own notices, in the visitor's language
        if bundle := translation_bundle(app, ctx, runtime.islands.values()):
            shared["i18n"] = bundle  # for self.t() in client components
        if runtime.page_scripts:
            shared["full"] = True  # scripts that set up what they find as they load: never swap this page in
        if runtime.interactive:
            return {
                **shared,
                "page": runtime.id,
                "rev": runtime.revision,
                "seq": runtime.seq,
                "csrf": ctx.session.csrf,  # interactive pages need a session to bind events to
                "endpoint": base + EVENT_PATH,
                "stream": base + STREAM_PATH if runtime.wants_stream else None,
                "ws": base + WS_PATH if app.websocket else None,
                "upload": base + UPLOAD_PATH if app.storage is not None else None,
                "upload_max": app.limits.max_upload_bytes,
            }
        if app.client_nav or runtime.islands or runtime.scripted:
            # No server events here, but the runtime still handles links, client components and operations.
            # A page the app lets browsers or CDNs cache holds no visitor's token: rational.call
            # fetches it from CSRF_PATH when a call needs one.
            current = ctx.peek_session()
            csrf = current.csrf if current is not None and runtime.page.cache_control is None else None
            return {**shared, "csrf": csrf}
        return None

    async def _respond(self, runtime: PageRuntime, root: Any, request: Request, ctx: Context) -> Response:
        app, page, base = self.app, runtime.page, base_path(request)
        manifest = self._manifest(runtime, ctx, base)
        head = request.method == "HEAD"  # wants the status and headers only: nothing will use this page view
        if runtime.interactive and not head:
            runtime.sync_session_revision()
            new = runtime.session is not None and runtime.session.fresh  # a first-time visitor
            if new and (spec := app.limits.new_visitor_limit) is not None:
                try:
                    await app.limiter.hit("rational.new_visitor_pages", spec, ctx)
                except RationalError as e:  # no cookie either: the next try counts as a new visitor again
                    ctx.discard_session()  # nor a session, which would push out those of real first-time visitors
                    return await error_page(app, request, e.status, e.message, e.headers)
            app.pages.put(runtime, new=new)
            runtime.served = True
            if app.resume is not None:
                await app.resume.save(runtime, ttl=UNUSED_TTL)  # until its first event or stream
        personal = manifest is not None and bool(manifest.get("page") or manifest.get("csrf"))  # this visitor's
        status = page.status or 200
        # What the page declares stands, except on a page that needs a sign-in; by default, an answer to someone
        # who sent a cookie or a token is theirs.
        visitor = runtime.auth is not None or (page.cache_control is None and from_a_visitor(request))
        headers = {
            "Cache-Control": "no-store" if personal else cache_control(page.cache_control, "no-cache", visitor=visitor)
        }

        async def send(response: Response) -> Response:
            await app.finish(request, response, ctx)
            if "set-cookie" in response.headers and not personal:
                response.headers["Cache-Control"] = "private, no-cache"  # a cookie must not be cached for others
            return response

        if page.etag and not personal and status == 200:
            etag = page.etag if page.etag.startswith(('"', 'W/"')) else f'"{page.etag}"'  # quoted, as HTTP requires
            headers["ETag"] = etag
            if _etag_matches(request.headers.get("if-none-match", ""), etag):
                return await send(Response(status_code=304, headers=headers))
        nonce = secrets.token_urlsafe(16) if app.csp else None
        if head:
            response = HTMLResponse(status_code=status, headers=headers)
            del response.headers["Content-Length"]  # it would say 0, and the page has not been written out
            app.apply_csp(response, nonce)
            return await send(response)
        title = page.title or self.title or app.title
        lang = page.lang or ctx.locale
        seo = app.seo.head(page, self.url(**request.path_params), title, lang) if app.seo else ""
        html = _document(
            app,
            request,
            nonce,
            page,
            seo=seo,
            body=to_html(root, component_ids=manifest is not None),
            title=title,
            description=page.description,
            lang=lang,
            page_css="".join(runtime.sheet.drain()),
            manifest=manifest,
            runtime_src=base + app.runtime_src,
            head_start=page.head_start,
            scripts=runtime.document_scripts(base),
        )
        response = HTMLResponse(html, status_code=status, headers=headers)
        app.apply_csp(response, nonce)
        return await send(response)


def _document(
    app: App, request: Request, nonce: str | None, page: Page | None = None, seo: str = "", **parts: Any
) -> str:
    """An HTML document with what the app and the ``page`` add to each: theme, icon, head. ``parts`` is the rest."""
    base = base_path(request)
    favicon, head_end, direction = (page.favicon, page.head_end, page.dir) if page else (None, "", None)
    return render_document(
        theme_href=base + app.theme_href if app.theme_href else None,
        data_theme=app.data_theme(request),
        nonce=nonce,
        favicon=_icon(app.favicon if favicon is None else favicon, base),
        head_extra=seo + app.head_extra(nonce, base) + head_end,
        dir=direction,
        **parts,
    )


def _etag_matches(if_none_match: str, etag: str) -> bool:
    """``If-None-Match`` compares weakly: ``W/`` makes no difference, and ``*`` matches anything."""
    opaque = etag.removeprefix("W/")
    return any(tag.strip() == "*" or tag.strip().removeprefix("W/") == opaque for tag in if_none_match.split(","))


def _icon(favicon: str | Literal[False] | None, base: str) -> str | Literal[False] | None:
    return with_base(favicon, base) if isinstance(favicon, str) else favicon


async def error_page(
    app: App, request: Request, status: int, message: str, headers: Mapping[str, str] | None = None
) -> HTMLResponse:
    """What answers instead of a page: the app's own (``App(error_page=...)``), else a small fixed one."""
    if app.error_page is not None:
        try:
            return await _app_error_page(app, request, app.error_page, status, message, headers)
        except Exception:  # whatever goes wrong, the visitor still gets an answer
            log.exception("the app's error page failed to render; the fixed one answers instead")
    return _fixed_error_page(app, request, status, message, headers)


def _fixed_error_page(
    app: App, request: Request, status: int, message: str, headers: Mapping[str, str] | None = None
) -> HTMLResponse:
    """A small HTML page that answers with ``status`` and ``message``, in the visitor's language."""
    ctx = Context(app, request)  # only for the visitor's language
    message = str(ctx.localize(message))
    home = escape_text(ctx.localize(Message("rw.page.home_link")))
    body = (
        '<main style="max-width:560px;margin:15vh auto;padding:0 16px">'
        f'<p style="color:var(--rw-color-muted);margin:0 0 8px">{status}</p>'
        f'<h1 style="margin:0 0 16px">{escape_text(message)}</h1>'
        f'<a href="{escape_attr(base_path(request) + "/")}">{home}</a>'
        "</main>"
    )
    nonce = secrets.token_urlsafe(16) if app.csp else None
    html = _document(app, request, nonce, body=body, title=f"{status} · {app.title}", lang=ctx.locale, page_css="")
    response = HTMLResponse(html, status_code=status, headers=headers)
    app.apply_csp(response, nonce, inline_styles=True)
    return response


async def _app_error_page(
    app: App,
    request: Request,
    page_type: type[Page],
    status: int,
    message: str,
    headers: Mapping[str, str] | None,
) -> HTMLResponse:
    """The app's error page as a whole document, so it keeps the site's header, navigation and theme."""
    from .runtime import PageRuntime

    ctx = Context(app, request)
    page = page_type(message=str(ctx.localize(message)))
    page.status = status  # the page's own status attribute, to serve and to show (as ``self.status``)
    runtime = PageRuntime(page, ctx, StyleSheet(app.compiler))
    runtime.base = base_path(request)
    try:
        root = await runtime.render_page()
        nonce = secrets.token_urlsafe(16) if app.csp else None
        html = _document(
            app,
            request,
            nonce,
            page,
            body=to_html(root),
            title=page.title or f"{status} · {app.title}",
            lang=page.lang or ctx.locale,
            page_css="".join(runtime.sheet.drain()),
        )
        response = HTMLResponse(html, status_code=status, headers=headers)
        app.apply_csp(response, nonce)
        return response
    finally:
        runtime.dispose()  # never kept: an error page holds no handlers the browser could call
