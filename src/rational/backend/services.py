"""Services: server-side operations, optionally exposed over HTTP with ``@remote``.

Nothing is reachable from the browser unless it is decorated with ``@remote``.
Remote methods get a typed FastAPI route (and OpenAPI entry), Pydantic
validation, authentication checks, CSRF protection for cookie sessions and
safe structured errors.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, TypeVar

from fastapi import Request, Response
from pydantic import create_model

from .. import access, markers
from ..errors import RationalError
from ..http import CSRF_HEADER, cache_control, csrf_ok, from_a_visitor, json_error
from ..messages import Message
from ..typehints import annotations_of

if TYPE_CHECKING:
    from ..access import Auth
    from ..app import App
    from ..context import Context
    from ..session import Session
    from .database import Database

F = TypeVar("F", bound=Callable[..., Any])


class Service:
    """Group related server operations. Instances are bound to one request context."""

    def __init__(self, context: Context) -> None:
        self.context = context

    @property
    def session(self) -> Session:
        """The session of the current request."""
        return self.context.session

    @property
    def user(self) -> Any:
        """The signed-in user, or ``None``."""
        return self.context.user

    @property
    def db(self) -> Database:
        """The app's database. Raises ``RuntimeError`` if the app has none."""
        return self.context.db

    def require_user(self) -> Any:
        """The signed-in user; raises ``Unauthorized`` if there is none."""
        return self.context.require_user()

    async def require_role(self, *names: str) -> Any:
        """The user, if they have one of these roles; else ``Unauthorized`` or ``Forbidden``."""
        return await self.context.require_role(*names)

    async def require_permission(self, *names: str) -> Any:
        """The user, if they have one of these permissions; else ``Unauthorized`` or ``Forbidden``."""
        return await self.context.require_permission(*names)


@dataclass(frozen=True, slots=True)
class RemoteSpec:
    """How a ``@remote`` method is exposed: its HTTP method, auth rule, path and ``Cache-Control`` header."""

    method: str
    auth: Auth | None
    path: str | None
    cache_control: str | None = None


def remote(
    fn: F | None = None,
    *,
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "POST",
    auth: Auth | None = None,
    path: str | None = None,
    cache_control: str | None = None,
) -> Any:
    """Expose a service method as an HTTP endpoint.

    Use ``GET`` only for safe, idempotent reads. Answers are ``no-store`` unless a ``GET`` says otherwise with
    ``cache_control="public, max-age=60"``. A method with ``auth`` always answers ``private``, and so does a
    method that declares nothing when the caller sends a cookie or an ``Authorization`` header.

    ``auth="required"`` rejects anonymous callers with 401. ``auth=role("admin")`` or
    ``auth=permission("users.delete")`` (see :mod:`rational.access`) also refuses signed-in callers who lack it,
    with 403, and holds for calls from your own code as well (see :func:`~rational.access.requires`);
    ``"required"`` guards the endpoint only.

    Raises:
        ValueError: ``auth`` is a text other than ``"required"``, or ``cache_control`` is set on a non-GET.
        TypeError: ``auth`` is a role or permission and the method is not ``async def``.
    """
    access.needs(auth)  # an unknown text such as auth="admin" must not quietly leave the method open
    if cache_control is not None and method.upper() != "GET":
        raise ValueError(f"only a GET answer can be cached; @remote(method={method!r}) takes no cache_control")

    def decorate(f: F) -> F:
        if auth is not None and any(need.kind != "signed_in" for need in access.needs(auth)):
            f = access.requires(auth)(f)
        setattr(f, markers.REMOTE, RemoteSpec(method.upper(), auth, path, cache_control))
        return f

    return decorate(fn) if fn is not None else decorate


def service_slug(cls: type) -> str:
    """``TodoService`` -> ``todo``; ``UserAccountService`` -> ``user-account``."""
    name = cls.__name__
    if name.endswith("Service") and name != "Service":
        name = name[: -len("Service")]
    return re.sub(r"(?<!^)(?=[A-Z])", "-", name).lower()


def register_service(app: App, cls: type) -> None:
    """Add the routes of the ``@remote`` methods of a ``Service`` subclass to the app.

    Raises ``TypeError`` if ``cls`` is not a ``Service`` subclass.
    """
    if not (isinstance(cls, type) and issubclass(cls, Service)):
        raise TypeError("@app.service decorates Service subclasses")
    tag = service_slug(cls)
    tags = list(app.fastapi.openapi_tags or [])
    if not any(t["name"] == tag for t in tags):
        tags.append({"name": tag, "description": inspect.getdoc(cls) or ""})
        app.fastapi.openapi_tags = tags
    for name, fn in inspect.getmembers(cls, predicate=inspect.isfunction):
        spec: RemoteSpec | None = getattr(fn, markers.REMOTE, None)
        if spec is not None:
            setattr(fn, markers.SERVICE, cls)  # ClientComponent.remote(Service.method) finds its route
            _add_route(app, cls, name, fn, spec)


async def call_remote(
    app: App, ctx: Context, service: type[Service], name: str, fn: Callable[..., Any], kwargs: dict[str, Any]
) -> Any:
    """Run the ``@remote`` method ``name`` of ``service`` for ``ctx``: its sign-in check, its ``@limit``
    budget and the app's handler policy. The HTTP endpoint and :meth:`ClientComponent.remote` both use it.
    """
    spec: RemoteSpec = getattr(fn, markers.REMOTE)
    await access.enforce(ctx, spec.auth)  # before anything of the method runs, and before it counts as a call
    await app.limiter.check(fn, ctx)
    return await app.invoke(getattr(service(ctx), name), kwargs=kwargs)


def _refuse_cross_site(request: Request, session: Session | None, context: Context) -> Response | None:
    """An error if another site's page could have sent this call with the visitor's cookies.

    With a framework session the CSRF token must match. Without one, a call that carries cookies (the
    app signs people in with its own, say) must carry the ``X-RW-CSRF`` header anyway, even empty, or
    an ``Authorization`` header: another site cannot add either without a CORS preflight, which these
    routes never grant with credentials. A body must be JSON, which no plain form or ``no-cors``
    request can send. A call without cookies (an API client with a bearer token) has nothing to forge.
    """
    if session is not None:
        if not csrf_ok(request, session):
            return json_error(403, "csrf", Message("rw.error.csrf"), context=context)
    elif request.cookies and CSRF_HEADER not in request.headers and "authorization" not in request.headers:
        return json_error(403, "csrf", "Missing CSRF header")
    has_body = request.headers.get("content-length", "0") != "0" or "transfer-encoding" in request.headers
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if has_body and media_type != "application/json" and not media_type.endswith("+json"):
        return json_error(415, "unsupported_media_type", "Send the body as application/json")
    return None


def _add_route(app: App, cls: type[Service], name: str, fn: Callable[..., Any], spec: RemoteSpec) -> None:
    params = list(inspect.signature(fn).parameters.values())[1:]
    names = [p.name for p in params]
    hints = annotations_of(fn, [*names, "return"], owner=f"{cls.__name__}.{name}")  # Annotated constraints too
    returns = hints.get("return", Any)
    response_model = None if returns in (Any, None, type(None)) else returns

    context_params = [
        inspect.Parameter("request", inspect.Parameter.KEYWORD_ONLY, annotation=Request),
        inspect.Parameter("response", inspect.Parameter.KEYWORD_ONLY, annotation=Response),
    ]
    body_model: Any = None
    if spec.method == "GET":
        arg_params = [
            inspect.Parameter(
                p.name, inspect.Parameter.KEYWORD_ONLY, annotation=hints.get(p.name, Any), default=p.default
            )
            for p in params
        ]
    else:
        fields: dict[str, Any] = {
            p.name: (hints.get(p.name, Any), ... if p.default is p.empty else p.default) for p in params
        }
        body_model = create_model(f"{cls.__name__}_{name}_Body", **fields)
        arg_params = [inspect.Parameter("body", inspect.Parameter.KEYWORD_ONLY, annotation=body_model)]

    async def endpoint(**kwargs: Any) -> Any:
        request: Request = kwargs.pop("request")
        response: Response = kwargs.pop("response")
        ctx = await app.context_for(request)
        refusal = _refuse_cross_site(request, ctx.peek_session(), ctx) if spec.method != "GET" else None
        if refusal is not None:
            await app.finish(request, refusal, ctx)
            return refusal
        if body_model is not None:
            body = kwargs.pop("body")
            kwargs = {field: getattr(body, field) for field in body_model.model_fields}
        async with app.session_lock(ctx):
            try:
                result = await call_remote(app, ctx, cls, name, fn, kwargs)
            except RationalError as e:
                error_response = json_error(
                    e.status, e.code, e.message, details=e.details, headers=e.headers, context=ctx
                )
                await app.finish(request, error_response, ctx)
                return error_response
            except Exception as e:  # noqa: BLE001 - a 500, and the error hooks hear of it
                message = f"error in remote {cls.__name__}.{name}"
                await app.report_error(
                    e, "remote", message, request=request, context=ctx, service=cls.__name__, method=name
                )
                error_response = json_error(500, "internal", Message("rw.error.internal"), context=ctx)
                await app.finish(request, error_response, ctx)
                return error_response
            visitor = spec.auth is not None or (spec.cache_control is None and from_a_visitor(request))
            response.headers["Cache-Control"] = cache_control(spec.cache_control, "no-store", visitor=visitor)
            await app.finish(request, response, ctx)
            if "set-cookie" in response.headers:  # a new session's cookie is never for a shared cache
                response.headers["Cache-Control"] = cache_control(spec.cache_control, "no-store", visitor=True)
            return result

    endpoint.__signature__ = inspect.Signature([*context_params, *arg_params])  # type: ignore[attr-defined]
    endpoint.__name__ = f"{cls.__name__}_{name}"
    route = spec.path or f"{app.api_prefix}/{service_slug(cls)}/{name.replace('_', '-')}"
    app.fastapi.add_api_route(
        route,
        endpoint,
        methods=[spec.method],
        response_model=response_model,
        name=f"{cls.__name__}.{name}",
        tags=[service_slug(cls)],
        summary=(fn.__doc__ or "").strip() or None,
    )
