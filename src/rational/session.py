"""Server-side browser sessions and bounded in-memory stores.

The browser only holds an opaque random id (``rw_sid`` cookie). The default store keeps
sessions in process memory; :mod:`rational.stores` persists them for several workers.
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import time
import weakref
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterator, Mapping, MutableMapping
from typing import Any, Generic, Protocol, TypeVar

from ._tracking import track_read
from .limits import NEW_VISITOR_TTL, TokenBucket

USER_KEY = "rw.user"

V = TypeVar("V")


class SessionListener(Protocol):
    """A page or socket that shows a session's data, and wants to hear when it changes."""

    def on_session_changed(self) -> None:
        """Called when the session's data has changed."""
        ...


def hashed_id(sid: str) -> str:
    """What stores and snapshots keep instead of a session id: whoever reads them gets no live token."""
    return hashlib.sha256(sid.encode()).hexdigest()


def user_key(user: Any) -> str:
    """What tells one user from another: their ``id`` (or a token's ``sub``), whatever else about them changes."""
    if isinstance(user, Mapping):
        return str(user.get("id", user.get("sub", user)))
    return str(getattr(user, "id", user))


class Session(MutableMapping[str, Any]):
    """Per-browser key/value data. Reads during render are tracked like state."""

    def __init__(self, sid: str) -> None:
        self.id = sid
        self.csrf = secrets.token_urlsafe(24)
        self.data: dict[str, Any] = {}
        self.state: dict[str, Any] = {}
        self.lock = asyncio.Lock()
        self.revision = 0
        self.rotated = False
        # Bookkeeping for persistent stores: the stored record this worker last read or wrote,
        # its write counter, the revision it reflects and when the record's expiry was renewed.
        self.synced: bytes | None = None
        self.version = 0
        self.saved_revision = -1
        self.touched_at: float | None = None
        self.started_at = time.time()  # when it got its id, and the browser the cookie that names it
        # Page runtimes and sockets that want to hear about changes; weak, so they can expire.
        self.listeners: weakref.WeakSet[SessionListener] = weakref.WeakSet()
        # A first-time visitor's session, until the browser comes back with the cookie (see rational.limits).
        self.fresh = False
        self.pages: OrderedDict[str, None] = OrderedDict()  # ids of its page views this process holds, oldest first
        self.events = TokenBucket()  # the event rate limit, shared by the session's page views

    def __getitem__(self, key: str) -> Any:
        track_read(("s", key))
        return self.data[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value
        self.bump()

    def __delitem__(self, key: str) -> None:
        del self.data[key]
        self.bump()

    def __iter__(self) -> Iterator[str]:
        return iter(self.data)

    def __len__(self) -> int:
        return len(self.data)

    def bump(self) -> None:
        """Count a new revision of the session's data and tell the listeners."""
        self.revision += 1
        for listener in list(self.listeners):
            listener.on_session_changed()

    @property
    def user(self) -> Any:
        """The user stored by ``login()``, or ``None``."""
        return self.get(USER_KEY)

    def login(self, user: Any) -> None:
        """Store the authenticated principal and rotate the session id (anti-fixation).

        What an anonymous visitor kept (a cart) stays. If somebody else was signed in, their data goes first.
        """
        previous = self.data.get(USER_KEY)
        if previous is not None and user_key(previous) != user_key(user):
            self.data.clear()
            self.state.clear()
        self[USER_KEY] = user
        self.rotated = True

    def logout(self) -> None:
        """Clear the session's data and state, and have its id replaced."""
        self.data.clear()
        self.state.clear()
        self.bump()
        self.rotated = True

    def allow_event(self, burst: int, per_second: float) -> bool:
        """Take one event from the bucket: ``burst`` at once, refilled at ``per_second``."""
        return self.events.take(burst, per_second)


class TTLStore(Generic[V]):
    """LRU map with idle expiry."""

    def __init__(self, ttl: float, max_items: int, on_evict: Callable[[V], None] | None = None) -> None:
        self.ttl = ttl
        self.max_items = max_items
        self.on_evict = on_evict
        self._items: OrderedDict[str, tuple[float, V]] = OrderedDict()

    def get(self, key: str | None) -> V | None:
        """The value for ``key``, or ``None`` if there is none or it sat idle too long. A hit counts as use."""
        if not key:
            return None
        entry = self._items.get(key)
        if entry is None:
            return None
        stamp, value = entry
        now = time.monotonic()
        if now - stamp > self.ttl:
            self._evict(key)
            return None
        self._items[key] = (now, value)
        self._items.move_to_end(key)
        return value

    def put(self, key: str, value: V) -> None:
        """Hold ``value`` under ``key``; the least recently used entries beyond ``max_items`` are evicted."""
        self._items[key] = (time.monotonic(), value)
        self._items.move_to_end(key)
        while len(self._items) > self.max_items:
            self._evict(next(iter(self._items)))

    def pop(self, key: str) -> V | None:
        """Remove ``key`` without calling ``on_evict``."""
        entry = self._items.pop(key, None)
        return None if entry is None else entry[1]

    def discard(self, key: str) -> None:
        """Remove ``key`` and call ``on_evict``, as expiry would."""
        self._evict(key)

    def sweep(self) -> int:
        """Evict the entries that sat idle longer than ``ttl``; returns how many went."""
        now = time.monotonic()
        expired = []
        for key, (stamp, _) in self._items.items():
            if now - stamp <= self.ttl:
                break  # least recently used first: the rest are younger
            expired.append(key)
        for key in expired:
            self._evict(key)
        return len(expired)

    def clear(self) -> None:
        """Evict everything (the app is shutting down)."""
        for key in list(self._items):
            self._evict(key)

    def values(self) -> list[V]:
        """Every value held."""
        return [value for _, value in self._items.values()]

    def __len__(self) -> int:
        return len(self._items)

    def _evict(self, key: str) -> None:
        entry = self._items.pop(key, None)
        if entry is not None and self.on_evict is not None:
            self.on_evict(entry[1])


class SessionBackend(Protocol):
    """What ``App`` needs from a session store; implement it to plug in Redis, a database, etc.

    ``get``, ``create`` and ``sweep`` are synchronous and local. The rest may talk to a store outside
    the process: ``load`` runs at the start of a request, ``rotate`` gives a session a new id and CSRF
    token (login, logout) before the response names the new id, and ``save`` runs when the request is
    done with the session. A purely in-memory store makes all three trivial. ``discard`` forgets at once
    a session whose browser never got the cookie. ``on_saved``, when set (``App(bus=...)`` sets it), is
    awaited after each write, so other workers can hear about the change. ``close`` lets go of
    connections when the app stops.
    """

    on_saved: Callable[[Session], Awaitable[None]] | None

    def get(self, sid: str | None) -> Session | None:
        """The session with this id if this process holds it, else ``None``."""
        ...

    def create(self) -> Session:
        """A new session."""
        ...

    def discard(self, session: Session) -> None:
        """Forget a session whose browser never got the cookie."""
        ...

    def sweep(self) -> int:
        """Drop the sessions that expired from memory; returns how many went."""
        ...

    async def load(self, sid: str | None) -> Session | None:
        """The session with this id, read from the store if it is not held here, or ``None``."""
        ...

    async def rotate(self, session: Session) -> None:
        """Give the session a new id and CSRF token."""
        ...

    async def save(self, session: Session) -> None:
        """Write the session, once the request is done with it."""
        ...

    async def close(self) -> None:
        """Let go of connections: the app is stopping."""
        ...


class SessionStore:
    """The default, in-process ``SessionBackend``.

    A new session waits in a smaller pool (``max_new``) until the browser comes back with its cookie,
    so requests that never do (a flood of anonymous requests) cannot push out the sessions in use.
    """

    def __init__(self, ttl: float = 60 * 60 * 24, max_items: int = 100_000, max_new: int = 10_000) -> None:
        self.on_saved: Callable[[Session], Awaitable[None]] | None = None  # one process: nobody to tell
        self._store: TTLStore[Session] = TTLStore(ttl, max_items)
        self._new: TTLStore[Session] = TTLStore(min(ttl, NEW_VISITOR_TTL), max_new)

    def get(self, sid: str | None) -> Session | None:
        """The session with this id from either pool, or ``None``."""
        session = self._store.get(sid)
        return session if session is not None else self._new.get(sid)  # an empty session is falsy

    async def load(self, sid: str | None) -> Session | None:
        """The session with this id, or ``None``. One whose browser came back with its cookie moves to the main pool."""
        session = self.get(sid)
        if session is not None:
            self._promote(session)
        return session

    async def save(self, session: Session) -> None:
        """Nothing to write: sessions live in this process."""

    async def close(self) -> None:
        """Nothing to release: sessions live in this process."""

    def create(self) -> Session:
        """A new session, held in the pool for new visitors until the browser comes back with its cookie."""
        session = Session(secrets.token_urlsafe(32))
        session.fresh = True
        self._new.put(session.id, session)
        return session

    async def rotate(self, session: Session) -> None:
        """Give the session a new id and CSRF token, and keep it in the main pool."""
        self._drop(session.id)
        session.id, session.started_at = secrets.token_urlsafe(32), time.time()
        session.csrf = secrets.token_urlsafe(24)
        session.fresh = False  # a sign-in or sign-out: a visitor who uses the site
        self._store.put(session.id, session)

    def sweep(self) -> int:
        """Drop the sessions that expired from both pools; returns how many went."""
        return self._store.sweep() + self._new.sweep()

    def discard(self, session: Session) -> None:
        """Forget a session whose browser never got the cookie (a first-time visitor whose page was refused)."""
        self._drop(session.id)

    def _promote(self, session: Session) -> None:
        """The browser came back with the cookie: keep the session in the main pool from now on."""
        if session.fresh:
            session.fresh = False
            self._new.pop(session.id)
            self._store.put(session.id, session)

    def _drop(self, sid: str) -> None:
        self._store.pop(sid)
        self._new.pop(sid)
