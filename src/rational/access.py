"""Who may do what: roles and permissions, declared where ``auth="required"`` is declared.

::

    @app.roles(permissions={"admin": ["users.delete"], "support": ["users.read"]})
    async def roles_of(user):                        # where roles come from is your business
        return user.roles

    @app.page("/admin", auth=role("admin"))          # a page: 403 for everyone else
    class Admin(Page): ...

    class Chat(Socket):
        auth = role("moderator", "admin")            # a socket: any one of these roles

    class UserService(Service):
        @remote(auth=permission("users.delete"))     # a @remote method: HTTP and client components
        async def delete(self, user_id: int): ...

    class Board(Component):
        @requires(permission("users.delete"))        # an event handler, or any method of your own
        async def remove(self, user_id: int): ...

        async def mount(self):
            await self.context.require_role("admin") # a check inside code

``auth`` takes ``"required"`` (any signed-in user), :func:`role` or :func:`permission`, or a tuple of
them, which must all hold. A visitor who is not signed in is sent to the sign-in page (or gets 401);
a signed-in visitor who lacks what is needed gets 403 with a message that says nothing about what
they would have seen.

Roles are looked up on every request, from the user the app's authenticator returns, so a role
that is removed stops counting at once, in page views that were opened before. Nothing the browser
sends is ever read as a role.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal, TypeVar

from . import markers
from .concurrency import maybe_await
from .errors import Forbidden, RationalError, Unauthorized

if TYPE_CHECKING:
    from .context import Context

F = TypeVar("F", bound=Callable[..., Any])


@dataclass(frozen=True, slots=True)
class Need:
    """What a caller must have: ``kind`` is ``"signed_in"``, ``"role"`` or ``"permission"``.

    For a role or permission, holding any one of ``names`` is enough. Build them with :func:`role` and
    :func:`permission`.
    """

    kind: Literal["signed_in", "role", "permission"]
    names: tuple[str, ...] = ()


Auth = Literal["required"] | Need | tuple[Literal["required"] | Need, ...]

SIGNED_IN = Need("signed_in")


def _checked(what: str, names: tuple[str, ...]) -> tuple[str, ...]:
    for name in names:
        if not isinstance(name, str) or not name:
            raise TypeError(f"{what} takes names as text, not {name!r}")
    return names


def _names(what: str, names: tuple[str, ...]) -> tuple[str, ...]:
    if not names:
        raise ValueError(f"{what}() needs at least one name")
    return _checked(f"{what}()", names)


def role(*names: str) -> Need:
    """Needs one of these roles: ``auth=role("admin")``, ``auth=role("editor", "admin")``."""
    return Need("role", _names("role", names))


def permission(*names: str) -> Need:
    """Needs one of these permissions: ``auth=permission("users.delete")``. See :meth:`App.roles`."""
    return Need("permission", _names("permission", names))


def needs(auth: Auth | None) -> tuple[Need, ...]:
    """What ``auth`` asks for, one :class:`Need` each; nothing for ``None``.

    Raises:
        ValueError: ``auth`` is a text other than ``"required"`` (once such a text meant "open to everyone").
        TypeError: ``auth`` is not ``"required"``, a :func:`role`, a :func:`permission` or a tuple of them.
    """
    if auth is None:
        return ()
    if isinstance(auth, Need):
        return (auth,)
    if auth == "required":
        return (SIGNED_IN,)
    if isinstance(auth, tuple) and auth:
        return tuple(n for part in auth for n in needs(part))
    if isinstance(auth, str):
        raise ValueError(f'auth={auth!r} is not known; use "required", role("name") or permission("name")')
    raise TypeError(f'auth must be "required", role(...), permission(...) or a tuple of them, not {auth!r}')


async def refusal(ctx: Context, auth: Auth | None) -> RationalError | None:
    """``Unauthorized`` for a visitor who is not signed in, ``Forbidden`` for one who lacks a role or
    permission, ``None`` if ``auth`` is satisfied (or there is none). Looked up now, never remembered."""
    wanted = needs(auth)
    if not wanted:
        return None
    if ctx.user is None:
        return Unauthorized()
    for need in wanted:
        if need.kind == "role" and not await ctx.has_role(*need.names):
            return Forbidden()
        if need.kind == "permission" and not await ctx.has_permission(*need.names):
            return Forbidden()
    return None


async def enforce(ctx: Context, auth: Auth | None) -> None:
    """Raise what :func:`refusal` returns.

    Raises:
        Unauthorized: not signed in.
        Forbidden: signed in, but lacking a role or permission.
    """
    error = await refusal(ctx, auth)
    if error is not None:
        raise error


def requires(auth: Auth) -> Callable[[F], F]:
    """Check ``auth`` every time this ``async`` method is called, by whatever path.

    For event handlers and any method of a component, service or socket. Unlike ``@remote(auth="required")``,
    which guards the HTTP endpoint only, this holds for calls from your own code too, such as a page calling
    ``self.use(Service).method()``, or a handler that a lambda calls: a missing role raises
    :class:`~rational.Forbidden` there as well.

    Raises:
        TypeError: the method is not ``async def`` (looking up roles may take a database).
        ValueError: ``auth`` is a text other than ``"required"``.
    """
    needs(auth)  # a mistake in the declaration fails now, not on the first request

    def decorator(fn: F) -> F:
        if not inspect.iscoroutinefunction(fn):
            raise TypeError(f"@requires needs an async def method; {getattr(fn, '__qualname__', fn)} is not")

        @functools.wraps(fn)
        async def guarded(self: Any, *args: Any, **kwargs: Any) -> Any:
            context = getattr(self, "context", None)
            if context is None:
                raise TypeError("@requires decorates methods of a component, service or socket, which have a context")
            await enforce(context, auth)
            return await fn(self, *args, **kwargs)

        setattr(guarded, markers.REQUIRES, auth)
        return guarded  # type: ignore[return-value]  # the same callable, as far as callers can tell

    return decorator


def _role_names(value: Any) -> frozenset[str]:
    """Role names from what a hook returned: a collection of text or enum members, or one of them."""
    if value is None:
        return frozenset()
    if isinstance(value, (str, Enum)):  # one role, never the letters of a string
        value = [value]
    names = set()
    for item in value:
        name = item.value if isinstance(item, Enum) else item
        if not isinstance(name, str):
            raise TypeError(f"roles are text, not {item!r}")
        names.add(name)
    return frozenset(names)


class Access:
    """Where roles come from, and what each role may do. ``App.roles`` sets it up; the context reads it."""

    def __init__(self) -> None:
        self.source: Callable[[Any], Any] | None = None
        self.grants: dict[str, frozenset[str]] = {}

    def grant(self, permissions: Mapping[str, Iterable[str]]) -> None:
        """Set what each role may do: ``permissions`` maps a role name to its permissions. Replaces earlier grants."""
        grants: dict[str, frozenset[str]] = {}
        for name, granted in permissions.items():
            if isinstance(granted, str):  # its letters would each become a permission
                raise TypeError(f"permissions[{name!r}] must be a list of names, not the text {granted!r}")
            grants[name] = frozenset(_checked(f"permissions[{name!r}]", tuple(granted)))
        self.grants = grants

    async def roles_of(self, user: Any) -> frozenset[str]:
        """The role names of ``user``, from the ``@app.roles`` hook.

        Raises ``RuntimeError`` if the app has no such hook.
        """
        if self.source is None:
            raise RuntimeError("roles are needed but the app does not know where they come from; use @app.roles")
        return _role_names(await maybe_await(self.source(user)))

    def permissions_of(self, roles: frozenset[str]) -> frozenset[str]:
        """The permissions granted to any of these roles."""
        return frozenset().union(*(self.grants.get(name, frozenset()) for name in roles))
