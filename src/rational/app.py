"""``App``: the composition root. Configuration, registration, sessions and the ASGI entry point."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import logging
import os
import secrets
import time
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from importlib import resources
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeVar

from fastapi import FastAPI, Request, Response
from starlette.requests import HTTPConnection
from starlette.types import Receive, Scope, Send

from . import endpoints
from .access import Access, Auth
from .assets import Adapter, Asset, FontFace, as_asset, font_preloads, font_rules, render_assets
from .bots import Limiter
from .client.registry import ClientModules
from .component import Page
from .concurrency import BackgroundTasks, SyncHandlers, cancel_and_wait, invoke, maybe_await, on_stop_signal
from .context import Context
from .dev import BOOT_PATH, DEV_SCRIPT_PATH, STYLE_SCRIPT_PATH, is_dev_environment
from .dev import error_page as dev_error_page
from .devstate import outlive_reloads
from .errors import ErrorInfo, RationalError, Redirect
from .health import Health
from .http import (
    READS,
    SESSION_COOKIE,
    THEME_COOKIE,
    BodyLimitMiddleware,
    ListedMethodsRoute,
    ScopedCORS,
    SecurityHeadersMiddleware,
    StaticDirectory,
    content_security_policy,
    cross_site_refusal,
    hsts_header,
    json_error,
    redirect_response,
)
from .i18n import I18n
from .limits import Limits
from .livesession import SessionSync
from .logging import Logging, TelemetryMiddleware, hide_secrets_in_access_log
from .messages import Message
from .pages import PageRoute, PathValues
from .pagestore import PageStore
from .resume import PageResumer
from .router import Router
from .runtime import PageRuntime
from .security import Box, Signer, secret_bytes
from .session import Session, SessionBackend, SessionStore
from .sockets import Rooms
from .storage import LocalStorage, Storage
from .styling.compiler import StyleCompiler
from .styling.responsive import Breakpoint
from .styling.style import Style
from .styling.theme import Theme, ThemeMode, get_theme
from .wire import UPLOAD_PATH

if TYPE_CHECKING:
    from .backend.database import Database
    from .bots import Captcha
    from .bus import Bus
    from .client.compiler import ClientModule
    from .metrics import Metrics
    from .pwa import Pwa
    from .seo import Seo
    from .stores import KeyValueStore

log = logging.getLogger("rational")

P = TypeVar("P", bound=type[Page])
T = TypeVar("T", bound=type)
S = TypeVar("S", bound=type)
F = TypeVar("F", bound=Callable[..., Any])

HTTP_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE"})


class Closeable(Protocol):
    """Something with an async ``close()``, such as a store, which the app closes when it stops."""

    async def close(self) -> None:
        """Release the resources held."""
        ...


SWEEP_SECONDS = 60  # how often expired pages and sessions are let go of
SHUTDOWN_TASK_SECONDS = 5  # how long background work (an email on its way, say) may finish at shutdown


def _theme_css(
    theme: Theme | None,
    mode: ThemeMode,
    adapter: Adapter | None,
    fonts: Sequence[FontFace],
    root_rules: Sequence[str],
    *,
    view_transitions: bool,
) -> str:
    """The app's own stylesheet: the theme, an adapter's rules that match its framework to the theme, the app's
    fonts, the view-transition opt-in and the app's own rules for ``<html>``."""
    css = theme.css(mode) if theme is not None else ""
    if css and adapter is not None:
        css += adapter.theme_css
    css += font_rules(fonts)
    if view_transitions:  # animated page changes: full loads (supporting browsers) and client navigation
        css += "@view-transition{navigation:auto}"
    return css + "".join(root_rules)


def _check_error_page(error_page: type[Page] | None) -> None:
    """The app's error page must be a ``Page`` class with a ``message`` prop; checked when the app is built,
    so a mistake names the line that made the app, not the first request that fails."""
    if error_page is None:
        return
    if not (isinstance(error_page, type) and issubclass(error_page, Page)):
        raise TypeError("error_page must be a Page subclass")
    if "message" not in error_page._rw_props:
        raise TypeError(f"{error_page.__name__} needs an annotated prop 'message' to be an error page")


def _check_secret_keys(current: str | None, old: Sequence[str]) -> None:
    """A key too short to sign with fails when the app is built, not at the first page that signs something."""
    if current is not None:
        secret_bytes(current, "App(secret_key=...) or RATIONAL_SECRET_KEY")
    for key in old:
        secret_bytes(key, "Each key in App(old_secret_keys=...) or RATIONAL_OLD_SECRET_KEYS")


class App:
    """A Rational Web application, and an ASGI app (``uvicorn module:app``).

    One origin serves pages at ``/``, ``@remote`` services under ``api_prefix`` (default
    ``/api``, with OpenAPI docs at ``/api/docs``) and framework assets under ``/_rational``.
    Run it with ``python app.py --dev`` or ``--prod`` (see :mod:`rational.cli`).

    Page views are held in process memory: run a single worker, or several with sticky sessions
    or page snapshots (``App(page_snapshots=...)``).
    """

    def __init__(
        self,
        *,
        title: str = "Rational App",
        description: str | None = None,
        version: str = "0.1.0",
        theme: str | Theme | None = "modern",
        theme_mode: ThemeMode = "system",
        root_style: Style | None = None,
        lang: str = "en",
        database: str | Database | None = None,
        breakpoints: Mapping[str, Breakpoint] | None = None,
        containers: Mapping[str, Breakpoint] | None = None,
        login_path: str | None = None,
        debug: bool | None = None,
        api_prefix: str = "/api",
        api_docs: bool = True,
        favicon: str | Literal[False] | None = None,
        secure_cookies: bool | None = None,
        csp: bool = False,
        hsts: int | str | None = None,
        session_store: SessionBackend | None = None,
        session_ttl: float = 24 * 60 * 60,
        limits: Limits | None = None,
        sync_handlers: SyncHandlers = "loop",
        client_nav: bool = False,
        view_transitions: bool = False,
        live_session: bool = False,
        api_only: bool = False,
        cors_origins: Sequence[str] = (),
        fine_patches: bool = True,
        websocket: bool = False,
        page_snapshots: KeyValueStore | None = None,
        page_snapshot_ttl: int = 60 * 60 * 24,
        bus: Bus | None = None,
        i18n: I18n | None = None,
        secret_key: str | None = None,
        old_secret_keys: Sequence[str] = (),
        adapter: Adapter | None = None,
        stylesheets: Sequence[str | Asset] = (),
        scripts: Sequence[str | Asset] = (),
        fonts: Sequence[FontFace] = (),
        storage: Storage | None = None,
        error_page: type[Page] | None = None,
    ) -> None:
        if sync_handlers not in ("loop", "thread"):
            raise ValueError("sync_handlers must be 'loop' or 'thread'")
        _check_error_page(error_page)
        if "*" in cors_origins and len(cors_origins) > 1:
            raise ValueError("cors_origins: use '*' on its own, or list the allowed origins")
        self.error_page = error_page
        self.api_only = api_only
        self.fine_patches = fine_patches
        self.websocket = websocket and not api_only
        self.i18n = i18n
        self._secret_key = secret_key or os.environ.get("RATIONAL_SECRET_KEY")
        env_old = os.environ.get("RATIONAL_OLD_SECRET_KEYS", "")  # comma-separated, newest first
        self._old_secret_keys = tuple(old_secret_keys) or tuple(k.strip() for k in env_old.split(",") if k.strip())
        if adapter is not None and adapter.needs_inline_styles and csp:
            raise ValueError(f"this adapter needs inline styles and cannot be used with csp=True ({adapter.notes})")
        self.stylesheets = (*(adapter.stylesheets if adapter else ()), *map(as_asset, stylesheets))
        self.scripts = (*(adapter.scripts if adapter else ()), *map(as_asset, scripts))
        self.fonts = tuple(fonts)
        self.cors_origins = tuple(cors_origins)
        self.limits = Limits() if limits is None else limits
        self.storage = storage  # where uploaded files are kept (see rational.storage), or None
        if isinstance(storage, LocalStorage):
            storage.bind(self)
        self.sync_handlers = sync_handlers
        self.client_nav = client_nav
        self.view_transitions = view_transitions
        self.live_session = live_session
        self.title = title
        self.api_docs = api_docs
        # None: no theme or reset stylesheet at all, for sites that bring their own CSS.
        self.theme = get_theme(theme) if theme is not None else None
        self.theme_mode = theme_mode
        self.lang = lang
        self.login_path = login_path
        self.debug = is_dev_environment() if debug is None else debug
        self.api_prefix = "/" + api_prefix.strip("/")
        self.favicon = favicon
        self.boot_id = secrets.token_hex(8)
        self.stopping = False  # set when the server is told to stop (see end_streams)
        self.secure_cookies = secure_cookies
        self.csp = csp
        self.session_ttl = session_ttl
        if self.debug:  # under the dev supervisor, what outlives a hot reload: see rational.devstate
            self._secret_key, session_store, page_snapshots = outlive_reloads(
                self._secret_key or None, session_store, page_snapshots, session_ttl
            )
        _check_secret_keys(self._secret_key, self._old_secret_keys)
        self.logging = Logging()
        self.health = Health(self)  # /_rational/live and /_rational/ready; @app.health.check adds to them

        self.compiler = StyleCompiler(self.theme or get_theme("modern"), breakpoints, containers)
        self.compiler.styles = {} if self.debug else None
        self.sessions: SessionBackend = SessionStore(ttl=session_ttl) if session_store is None else session_store
        self.bus = bus
        self.background = BackgroundTasks()  # work nobody waits for: an email on its way, say
        self.session_sync = SessionSync(self)  # live sessions across workers, over the bus
        self.rooms = Rooms(self)  # WebSocket rooms (Socket.join / publish)
        if bus is not None:
            self.sessions.on_saved = self.session_sync.announce
        self.pages = PageStore(self.limits)
        self.routes: dict[str, PageRoute] = {}  # by route path
        self.seo: Seo | None = None  # set by rational.seo.Seo
        self.metrics: Metrics | None = None  # set by rational.metrics.Metrics
        self.captcha: Captcha | None = None  # set by rational.bots.Captcha
        self.pwa: Pwa | None = None  # set by rational.pwa.Pwa
        self.limiter = Limiter()  # counts @limit calls; Limiter(RedisSessionDriver(...)) across workers
        self.min_form_seconds = 2.0  # @human: a person takes at least this long to fill in a form
        # Origins to add to the Content-Security-Policy, by directive: {"frame-src": ["https://..."]}.
        self.csp_sources: dict[str, list[str]] = {}
        self.exported_files: list[str] = []  # extra paths a static export writes (sitemap.xml, ...)
        self._routes_by_class: dict[type[Page], list[PageRoute]] = {}
        self.resume: PageResumer | None = (
            PageResumer(self, page_snapshots, page_snapshot_ttl) if page_snapshots is not None else None
        )
        if self.resume is not None:
            self.pages.on_dropped = self.resume.forget_soon  # a quota bounds what the store holds, too
        self.services: list[type] = []
        self.authenticator: Callable[[Context], Any] | None = None
        self.access = Access()  # where roles come from and what they grant: see App.roles
        self._startup: list[Callable[[], Any]] = []
        self._shutdown: list[Callable[[], Any]] = []
        self._error_hooks: list[Callable[[ErrorInfo], Any]] = []
        self._startup_error: BaseException | None = None

        if isinstance(database, str):
            from .backend.database import Database

            database = Database(database)
        self.db: Database | None = database

        self.root_style = root_style  # the style of <html>, which no component renders
        root_rules = self.compiler.root_rules(root_style) if root_style is not None else ()
        self.theme_css = _theme_css(
            self.theme, theme_mode, adapter, self.fonts, root_rules, view_transitions=view_transitions
        )
        self.theme_href: str | None = f"/_rational/theme.css?v={_digest(self.theme_css)}" if self.theme_css else None
        static = resources.files("rational").joinpath("static")
        self.runtime_js = static.joinpath("runtime.js").read_text("utf-8")
        self.islands_js = static.joinpath("islands.js").read_text("utf-8")
        self.dev_js = static.joinpath("dev.js").read_text("utf-8")
        self.stylebuilder_js = static.joinpath("stylebuilder.js").read_text("utf-8")
        self.runtime_src = f"/_rational/runtime.js?v={_digest(self.runtime_js)}"
        self.islands_src = f"/_rational/islands.js?v={_digest(self.islands_js)}"
        self.client = ClientModules(self.compiler)  # client component modules, compiled on first use

        self.fastapi = FastAPI(
            title=title,
            description=description or "",
            version=version,
            lifespan=self._lifespan,
            docs_url=None,  # replaced by a CSRF-aware Swagger UI page, see rational.apidocs
            redoc_url=None,
            openapi_url=f"{self.api_prefix}/openapi.json" if api_docs else None,
        )
        self.fastapi.router.route_class = ListedMethodsRoute
        # An upload counts its own bytes (Limits.max_upload_bytes): a file may be larger than a request body.
        self.fastapi.add_middleware(BodyLimitMiddleware, limit=self.limits.max_request_bytes, exempt=(UPLOAD_PATH,))
        self.fastapi.add_middleware(TelemetryMiddleware, telemetry=self.logging)
        self.fastapi.add_middleware(SecurityHeadersMiddleware, hsts=hsts_header(hsts))
        if self.cors_origins:
            self.fastapi.add_middleware(ScopedCORS, prefix=self.api_prefix, origins=self.cors_origins)
        endpoints.install(self)

    # -- registration ------------------------------------------------------------------

    def page(
        self,
        path: str,
        *,
        title: str | None = None,
        auth: Auth | None = None,
        paths: PathValues | Callable[[], PathValues | Awaitable[PathValues]] | None = None,
    ) -> Callable[[P], P]:
        """Register a ``Page`` subclass at ``path``. ``{name}`` segments become typed props.

        ``paths`` lists the parameter values a static export writes, one page each, such as
        ``[{"slug": "faq"}, {"slug": "install"}]``; or a function returning them — an ``async
        def`` works too, so the slugs can come from a database query.
        """
        if self.api_only:
            raise TypeError("this App is api_only=True and serves no pages; remove api_only or use @app.service")

        def decorator(cls: P) -> P:
            if not (isinstance(cls, type) and issubclass(cls, Page)):
                raise TypeError("@app.page decorates Page subclasses")
            route = PageRoute(self, path, cls, title, auth, paths)

            async def endpoint(request: Request) -> Response:
                return await route(request)

            endpoint.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
                [
                    inspect.Parameter(
                        "request",
                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                        annotation=Request,
                    )
                ],
                return_annotation=Response,
            )
            if path in self.routes:
                raise TypeError(f"a page is already registered at {path!r} ({self.routes[path].page.__name__})")
            self.fastapi.add_api_route(
                path,
                endpoint,
                methods=[*READS],
                response_model=None,
                include_in_schema=False,
                name=cls.__name__,
            )
            self.routes[path] = route
            self._routes_by_class.setdefault(cls, []).append(route)
            return cls

        return decorator

    def endpoint(
        self,
        path: str,
        *,
        methods: Sequence[str] = ("GET",),
        csrf: bool = True,
        name: str | None = None,
    ) -> Callable[[F], F]:
        """Register a plain HTTP endpoint at ``path``, for callers that are not this app's browser: a mail
        client's one-click unsubscribe (RFC 8058), another service's webhook.

        The handler receives the request's :class:`~rational.Context` — ``context.request`` is the Starlette
        request, ``context.session`` the visitor's session when they carry the cookie — and returns a
        ``Response``. A ``def`` handler runs in a worker thread (``@threaded(enabled=False)`` keeps it on the
        event loop), and ``@limit``, ``@timeout`` and ``Limits(handler_timeout=...)`` apply as they do to
        ``@remote``. The app's ``on_error`` hooks hear of a raising handler (as ``kind="endpoint"``) and the
        answer is a 500; a ``RationalError`` such as ``redirect("/somewhere")`` or ``NotFound`` becomes its own
        status and headers. Either way the session is saved before the answer goes out, and requests of one
        session run one at a time.

        Unlike ``@remote`` there is no JSON-only rule, and with ``csrf=False`` there is no cross-site check
        at all: the handler authenticates the caller itself (a signed token in the URL, a verified webhook
        signature) — a mail client's POST carries no cookies and no headers. With ``csrf=True`` (the default)
        a request that is not a ``GET`` must pass the same check ``@remote`` does. ``methods`` is one or more
        HTTP verbs, and ``name`` is the route's name for ``url_path_for`` (default: the handler's). A handler
        that returns something other than a ``Response`` is reported through the error hooks::

            @app.endpoint("/email/unsubscribe", methods=["POST"], csrf=False)
            async def one_click(context: Context) -> Response:
                ...  # verify the signed token in the query, mark the address unsubscribed
                return Response(status_code=200)

        Raises:
            ValueError: ``methods`` is not a list of HTTP verbs.
        """
        verbs = [method.upper() for method in methods]
        if not verbs or any(method not in HTTP_METHODS for method in verbs):
            raise ValueError(f"endpoint {path!r} takes HTTP verbs, got {methods!r}")

        def decorate(fn: F) -> F:
            async def answer(request: Request, ctx: Context) -> Response:
                refusal = cross_site_refusal(request, ctx.peek_session(), ctx) if csrf else None
                if refusal is not None:
                    return refusal
                try:
                    await self.limiter.check(fn, ctx)
                    result = await invoke(fn, (ctx,), timeout=self.limits.handler_timeout, threads=True)
                    if not isinstance(result, Response):
                        raise TypeError(f"the handler of {path!r} returned {type(result).__name__}, not a Response")
                    return result
                except Redirect as e:  # on purpose: the answer is the redirect itself
                    return redirect_response(request, e)
                except RationalError as e:
                    return json_error(e.status, e.code, e.message, details=e.details, headers=e.headers, context=ctx)
                except Exception as e:  # noqa: BLE001 - a 500, and the error hooks hear of it
                    await self.report_error(e, "endpoint", f"error in endpoint {path}", request=request, context=ctx)
                    return json_error(500, "internal", Message("rw.error.internal"), context=ctx)

            async def handle(request: Request) -> Response:
                ctx = await self.context_for(request)
                async with self.session_lock(ctx):  # which saves what the handler changed in the session
                    response = await answer(request, ctx)
                    await self.finish(request, response, ctx)
                return response

            self.fastapi.add_api_route(path, handle, methods=verbs, include_in_schema=False, name=name or fn.__name__)
            return fn

        return decorate

    def socket(self, path: str) -> Callable[[S], S]:
        """Register a :class:`~rational.Socket` class to answer WebSocket connections at ``path``."""

        def decorator(cls: S) -> S:
            from .sockets import Socket, socket_endpoint

            if not (isinstance(cls, type) and issubclass(cls, Socket)):
                raise TypeError("@app.socket decorates Socket subclasses")
            self.fastapi.add_api_websocket_route(path, socket_endpoint(self, cls))
            return cls

        return decorator

    def service(self, cls: T) -> T:
        """Register a ``Service``: each ``@remote`` method becomes a typed HTTP endpoint."""
        from .backend.services import register_service

        register_service(self, cls)
        self.services.append(cls)
        return cls

    def include(self, router: Router) -> None:
        """Register everything a :class:`~rational.Router` recorded: pages, sockets, services and hooks."""
        for entry in router.pages:
            self.page(entry.path, title=entry.title, auth=entry.auth, paths=entry.paths)(entry.page)
        for path, socket in router.sockets:
            self.socket(path)(socket)
        for service in router.services:
            self.service(service)
        for hook in router.startup:
            self.on_startup(hook)
        for hook in router.shutdown:
            self.on_shutdown(hook)

    def url_for(self, page: type[Page], **params: Any) -> str:
        """The URL of a registered page class, with its path parameters filled in from ``params``.

        Raises ``KeyError`` if the page is not registered, and ``ValueError`` if it has several paths and
        ``_path`` does not choose one.
        """
        routes = self._routes_by_class.get(page)
        if not routes:
            raise KeyError(f"no page registered for {page.__name__}")
        path = params.pop("_path", None)
        if len(routes) > 1 and path is None:
            raise ValueError(
                f"{page.__name__} is registered at multiple paths ({', '.join(r.path for r in routes)}); "
                "pass _path=<route> to choose one"
            )
        route = routes[0] if path is None else next(r for r in routes if r.path == path)
        return route.url(**params)

    def on_startup(self, fn: Callable[[], Any]) -> Callable[[], Any]:
        """Register a startup hook (sync or async), run when the app starts. Works as a decorator."""
        self._startup.append(fn)
        return fn

    def on_shutdown(self, fn: Callable[[], Any]) -> Callable[[], Any]:
        """Register a shutdown hook (sync or async), run when the app stops."""
        self._shutdown.append(fn)
        return fn

    def on_error(self, fn: Callable[[ErrorInfo], Any]) -> Callable[[ErrorInfo], Any]:
        """Register an error hook (sync or async) for unhandled exceptions.

        Hooks cover pages, event handlers, ``@remote`` methods, jobs, a page's background tasks and
        sockets, and are how Sentry and similar services plug in. Exceptions raised by a hook are
        logged and discarded: error hooks must never break error handling.
        """
        self._error_hooks.append(fn)
        return fn

    async def report_error(
        self,
        exc: BaseException,
        kind: str,
        message: str,
        *,
        request: Request | None = None,
        context: Context | None = None,
        level: int = logging.ERROR,
        **extra: Any,
    ) -> None:
        """Log an unhandled exception and tell the ``on_error`` hooks. Never raises."""
        log.log(level, message, exc_info=(type(exc), exc, exc.__traceback__))
        info = ErrorInfo(exc, kind, request, context, extra)
        for hook in self._error_hooks:
            try:
                await maybe_await(hook(info))
            except Exception:
                log.exception("error hook %r failed", getattr(hook, "__name__", hook))

    def authenticate(self, fn: Callable[[Context], Any]) -> Callable[[Context], Any]:
        """Replace the default authenticator (``session.user``).

        ``fn(context)`` (sync or async) returns the principal or ``None``; it runs once per request.
        """
        self.authenticator = fn
        return fn

    def roles(
        self, fn: Callable[[Any], Any] | None = None, *, permissions: Mapping[str, Iterable[str]] | None = None
    ) -> Any:
        """Say where roles come from, and optionally what each role may do.

        ``fn(user)`` (sync or async) gets the user the authenticator returned and returns their roles: a
        list of names, or one. It runs on every request that needs a role, so read the roles from your
        database or the user you just loaded, never from the session. ``permissions`` maps a role to the
        permissions it grants, for ``permission("users.delete")``::

            @app.roles(permissions={"admin": ["users.read", "users.delete"], "support": ["users.read"]})
            async def roles_of(user):
                return user.roles

        Raises:
            TypeError: a role's permissions are one text instead of a list, or a name is not text.
        """
        if permissions is not None:
            self.access.grant(permissions)  # a mistake in the mapping fails here, not on the first request

        def decorator(source: Callable[[Any], Any]) -> Callable[[Any], Any]:
            self.access.source = source
            return source

        return decorator(fn) if fn is not None else decorator

    def static(self, path: str, directory: str) -> None:
        """Serve the files in ``directory`` under ``path``. In ``--dev``, a URL whose capitals differ from
        the file's name logs a warning: it works on Windows and macOS, and is a 404 on Linux servers."""
        files = StaticDirectory(directory=directory, url=path, debug=lambda: self.debug)
        self.fastapi.mount(path, files, name=f"static:{path}")

    def run(self, argv: list[str] | None = None, **overrides: Any) -> None:
        """Serve from the command line: ``python app.py --dev`` or ``python app.py --prod``.

        ``argv`` defaults to ``sys.argv[1:]``. A keyword named like a flag (``mode``, ``host``, ``port``,
        ``workers``, ``root_path``, ``log_level`` and the others) beats that flag; any other keyword goes to
        ``uvicorn.run``, also under hot reload. See :mod:`rational.cli`.
        """
        from .cli import serve

        serve(self, argv, **overrides)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """ASGI entry point: hands the request to the FastAPI app, or shows the startup error page if startup failed."""
        if (
            self._startup_error is not None
            and scope["type"] == "http"
            and not scope["path"].endswith((DEV_SCRIPT_PATH, BOOT_PATH))
        ):
            await dev_error_page(Request(scope), self._startup_error, stage="while starting the app")(
                scope, receive, send
            )
            return
        await self.fastapi(scope, receive, send)

    # -- request context & sessions -----------------------------------------------------------

    async def load_session(self, conn: HTTPConnection) -> Session | None:
        """The session the request's (or WebSocket handshake's) cookie names, if the store has it.

        One older than ``session_ttl`` is over: the browser dropped its cookie by then, so whoever still
        sends the id is not that browser, and using it must not keep a stolen one alive.
        """
        session = await self.sessions.load(conn.cookies.get(SESSION_COOKIE))
        if session is not None and time.time() - session.started_at > self.session_ttl:
            return None
        return session

    async def context_for(self, conn: HTTPConnection, session: Session | None = None) -> Context:
        """The context of a request or a WebSocket connection; ``session`` defaults to the cookie's."""
        if session is None:
            session = await self.load_session(conn)
        if isinstance(conn, Request):
            ctx = Context(self, conn, session)
            conn.state.rational_context = ctx
        else:
            ctx = Context(self, None, session)
            ctx.websocket = conn
        await self.resolve_user(ctx)
        return ctx

    async def invoke(
        self, fn: Callable[..., Any], args: tuple[Any, ...] = (), kwargs: dict[str, Any] | None = None
    ) -> Any:
        """Call a handler, ``@remote`` method or the like with the app's timeout and thread policy.

        ``@timeout`` and ``@threaded`` on ``fn`` take precedence (see :mod:`rational.concurrency`).
        """
        return await invoke(
            fn, args, kwargs, timeout=self.limits.handler_timeout, threads=self.sync_handlers == "thread"
        )

    async def resolve_user(self, ctx: Context) -> None:
        """Ask the authenticator, if the app has one, who is calling."""
        if self.authenticator is not None:
            ctx.set_user(await maybe_await(self.authenticator(ctx)))

    async def commit_session(self, ctx: Context) -> bool:
        """Apply a pending id rotation (login, logout). Returns True if the browser needs a new cookie."""
        session = ctx.peek_session()
        if session is None:
            return False
        if session.rotated:
            if self.resume is not None:  # they name the id this session had: nothing could resume them
                await self.resume.forget(session.pages)
            await self.sessions.rotate(session)
            session.rotated = False
            ctx.session_created = True
            self.session_sync.renamed(session)
        return ctx.session_created

    @property
    def secret_key(self) -> str:
        """The app's secret for signed and encrypted cookies: ``App(secret_key=...)`` or ``RATIONAL_SECRET_KEY``.

        In development a random one is made up per process (signed cookies then reset on restart).
        """
        if self._secret_key is None:
            if not self.debug:
                raise RuntimeError(
                    "signed and encrypted cookies need a secret: App(secret_key=...) or RATIONAL_SECRET_KEY "
                    '(python -c "import secrets; print(secrets.token_urlsafe(32))")'
                )
            self._secret_key = secrets.token_urlsafe(32)
        return self._secret_key

    def signer(self, salt: str) -> Signer:
        """A :class:`~rational.security.Signer` for ``salt`` that signs with the current secret key and
        still accepts values signed with ``old_secret_keys`` (key rotation)."""
        return Signer(self.secret_key, salt=salt, extra_secrets=self._old_secret_keys)

    def box(self, salt: str) -> Box:
        """A :class:`~rational.security.Box` for ``salt``, with the same key rotation as :meth:`signer`."""
        return Box(self.secret_key, salt=salt, extra_secrets=self._old_secret_keys)

    def cookie_secure(self, request: Request) -> bool:
        """Whether cookies set on this request's response carry the ``Secure`` flag."""
        return self.secure_cookies if self.secure_cookies is not None else request.url.scheme == "https"

    async def finish(self, request: Request, response: Response, ctx: Context) -> None:
        """Persist session changes (creation, id rotation) and cookies set during the request."""
        if request.method == "HEAD":
            ctx.discard_session()  # a monitor asks every minute, and never sends the cookie back
        secure = self.cookie_secure(request)
        ctx.apply_cookies(response, secure=secure)
        if await self.commit_session(ctx):
            response.set_cookie(
                SESSION_COOKIE,
                ctx.session.id,
                max_age=int(self.session_ttl),
                httponly=True,
                samesite="lax",
                secure=secure,
                path="/",
            )

    @asynccontextmanager
    async def session_lock(self, ctx: Context) -> AsyncIterator[None]:
        """Serialize requests that mutate a session shared by multiple pages, then persist it."""
        session = ctx.peek_session()
        if session is None:
            try:
                yield
            finally:
                await self._save_session(ctx)  # the request may have created a session meanwhile
            return
        async with session.lock:
            try:
                yield
            finally:
                await self._save_session(ctx)

    async def _save_session(self, ctx: Context) -> None:
        session = ctx.peek_session()
        if session is not None:
            await self.commit_session(ctx)  # even if the request failed: never store a login under the old id
            await self.sessions.save(session)

    def data_theme(self, request: Request) -> str | None:
        """The ``light`` or ``dark`` theme to set on this request's page, or ``None`` to follow the system."""
        if self.theme is None:
            return None
        chosen = request.cookies.get(THEME_COOKIE)
        if chosen in ("light", "dark"):
            return chosen
        return None if self.theme_mode == "system" else self.theme_mode

    # -- pages ---------------------------------------------------------------------------------------

    async def page_for(self, request: Request, page_id: str | None, *, rev: int | None = None) -> PageRuntime | None:
        """The live runtime for ``page_id``.

        With page snapshots, it is rebuilt when this process does not hold it, or holds a copy older
        than revision ``rev`` (the browser's) because another worker handled the latest events.
        """
        live = self.pages.get(page_id)
        if self.resume is None or (live is not None and (rev is None or live.revision >= rev)):
            return live
        return await self.resume.resume(request, page_id, rev=rev)

    # -- client components ------------------------------------------------------------------------

    def client_module(self, cls: type) -> ClientModule | None:
        """The compiled JavaScript of a client component class (compiled once, then cached).

        ``None`` only while ``cls`` itself is being compiled (a component that creates itself).
        """
        return self.client.get(cls)

    @property
    def client_modules(self) -> tuple[ClientModule, ...]:
        """Every client component module compiled so far (for static export)."""
        return self.client.all()

    def head_extra(self, nonce: str | None, base: str = "") -> str:
        """Fonts to load early, configured stylesheets and scripts, the web app manifest (with ``Pwa``), then the
        dev script (debug only)."""
        assets = font_preloads(self.fonts, base) + render_assets(self.stylesheets, self.scripts, base, nonce)
        pwa = self.pwa.head(nonce, base) if self.pwa is not None else ""
        return assets + pwa + self.dev_head(nonce, base)

    def apply_csp(self, response: Response, nonce: str | None, *, inline_styles: bool = False) -> None:
        """Set the page's ``Content-Security-Policy``, when ``App(csp=True)`` gave it a nonce."""
        if nonce is None:
            return
        sources = {
            **self.csp_sources,
            "script-src": _with_origins(
                [*self.csp_sources.get("script-src", ()), *self.client.origins()], self.scripts
            ),
            "style-src": _with_origins(self.csp_sources.get("style-src", ()), self.stylesheets),
        }
        if fonts := _with_origins(self.csp_sources.get("font-src", ()), [Asset(font.src) for font in self.fonts]):
            sources["font-src"] = fonts
        response.headers["Content-Security-Policy"] = content_security_policy(
            nonce, inline_styles=inline_styles, sources=sources
        )

    def dev_head(self, nonce: str | None, base: str = "") -> str:
        """The script tags of live reload, the error overlay and the devtools, in debug mode only."""
        if not self.debug:
            return ""
        nonce_attr = f' nonce="{nonce}"' if nonce else ""
        return "".join(
            f'<script src="{base}{path}" defer{nonce_attr}></script>' for path in (DEV_SCRIPT_PATH, STYLE_SCRIPT_PATH)
        )

    # -- cross-worker live sessions ------------------------------------------------------------

    @property
    def bus_origin(self) -> str:
        """This process on the bus. Not the boot id alone: workers forked from a process that already
        imported the app (``gunicorn --preload``) share it, and would take each other's news for their own."""
        return f"{self.boot_id}.{os.getpid()}"

    def follow_sessions(self, session: Session) -> None:
        """Hear about changes other workers make to ``session`` (a page or socket here shows its data)."""
        self.session_sync.follow(session)

    @asynccontextmanager
    async def _lifespan(self, _app: FastAPI) -> AsyncIterator[None]:
        hide_secrets_in_access_log()
        await self._start()
        loop = asyncio.get_running_loop()
        self.stopping = False
        # Open push streams never finish by themselves: end them as soon as the server is told to stop,
        # or it waits for them until its graceful timeout (30 seconds) and only then runs on_shutdown.
        undo_stop_signal = on_stop_signal(lambda: loop.call_soon_threadsafe(self.end_streams))
        sweeper = loop.create_task(self._sweep_forever())
        try:
            yield
        finally:
            undo_stop_signal()
            await cancel_and_wait([sweeper])
            self.pages.clear()  # unmount() runs, open streams end
            await self.background.finish(SHUTDOWN_TASK_SECONDS)
            await self._stop()

    async def _start(self) -> None:
        """Run the startup hooks. In debug mode a failure is shown on every page instead of stopping the server."""
        try:
            if isinstance(self.storage, LocalStorage):
                self.secret_key  # noqa: B018 - links to local files are signed: fail now, not at the first upload
                self.storage.remove_stale()
            for fn in self._startup:
                await maybe_await(fn())
        except Exception as exc:
            if not self.debug:
                raise
            traceback.print_exception(type(exc), exc, exc.__traceback__)
            self._startup_error = exc

    async def _stop(self) -> None:
        """Run the shutdown hooks (newest first), then close the stores, the bus and the database.

        A failure stops none of the others.
        """
        for fn in reversed(self._shutdown):
            try:
                await maybe_await(fn())
            except Exception:
                log.exception("error in shutdown hook %r", fn)
        stores: list[tuple[str, Closeable]] = [
            ("session store", self.sessions),
            ("rate limiter's store", self.limiter.driver),
        ]
        if self.storage is not None:
            stores.append(("file storage", self.storage))
        if self.resume is not None:
            stores.append(("page snapshot store", self.resume.driver))
        if self.bus is not None:
            stores.append(("bus", self.bus))
        for name, store in stores:
            try:
                await store.close()
            except Exception:
                log.exception("could not close the %s", name)
        if self.db is not None:
            await self.db.dispose()

    def end_streams(self) -> None:
        """End every open push stream and refuse new ones: the server is stopping. Browsers reconnect by
        themselves, to the next process."""
        self.stopping = True
        for runtime in self.pages.values():
            runtime.push.publish(None)

    async def _sweep_forever(self) -> None:
        while True:
            await asyncio.sleep(SWEEP_SECONDS)
            try:
                self.pages.sweep()
                self.sessions.sweep()
            except Exception:
                log.exception("could not sweep expired pages and sessions")


def _with_origins(sources: Sequence[str], assets: Sequence[Asset]) -> list[str]:
    return sorted({*sources, *(asset.origin for asset in assets if asset.origin)})


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:10]
