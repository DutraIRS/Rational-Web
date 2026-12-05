"""Server-side browser sessions and bounded in-memory stores.

The browser only holds an opaque random id (``rw_sid`` cookie). The default store keeps
sessions in process memory; :mod:`rational.stores` persists them for several workers.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import secrets
import time
import weakref
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterator, MutableMapping
from typing import Any, Generic, Protocol, TypeVar

from ._tracking import track_read
from .limits import NEW_VISITOR_TTL

USER_KEY = "rw.user"

V = TypeVar("V")


class SessionListener(Protocol):
    """A page or socket that shows a session's data, and wants to hear when it changes."""

    def on_session_changed(self) -> None: ...


def hashed_id(sid: str) -> str:
    """What stores and snapshots keep instead of a session id: whoever reads them gets no live token."""
    return hashlib.sha256(sid.encode()).hexdigest()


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
        # Page runtimes and sockets that want to hear about changes; weak, so they can expire.
        self.listeners: weakref.WeakSet[SessionListener] = weakref.WeakSet()
        # A first-time visitor's session, until the browser comes back with the cookie (see rational.limits).
        self.fresh = False
        self.pages: OrderedDict[str, None] = OrderedDict()  # ids of its page views this process holds, oldest first
        self.event_tokens = math.inf  # the event rate limit's bucket, shared by the session's page views
        self.event_stamp = time.monotonic()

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
        self.revision += 1
        for listener in list(self.listeners):
            listener.on_session_changed()

    @property
    def user(self) -> Any:
        return self.get(USER_KEY)

    def login(self, user: Any) -> None:
        """Store the authenticated principal and rotate the session id (anti-fixation)."""
        self[USER_KEY] = user
        self.rotated = True

    def logout(self) -> None:
        self.data.clear()
        self.state.clear()
        self.bump()
        self.rotated = True

    def allow_event(self, burst: int, per_second: float) -> bool:
        """Take one event from the bucket: ``burst`` at once, refilled at ``per_second``."""
        now = time.monotonic()
        self.event_tokens = min(burst, self.event_tokens + (now - self.event_stamp) * per_second)
        self.event_stamp = now
        if self.event_tokens < 1:
            return False
        self.event_tokens -= 1
        return True


class TTLStore(Generic[V]):
    """LRU map with idle expiry."""

    def __init__(self, ttl: float, max_items: int, on_evict: Callable[[V], None] | None = None) -> None:
        self.ttl = ttl
        self.max_items = max_items
        self.on_evict = on_evict
        self._items: OrderedDict[str, tuple[float, V]] = OrderedDict()

    def get(self, key: str | None) -> V | None:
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

    def get(self, sid: str | None) -> Session | None: ...
    def create(self) -> Session: ...
    def discard(self, session: Session) -> None: ...
    def sweep(self) -> int: ...
    async def load(self, sid: str | None) -> Session | None: ...
    async def rotate(self, session: Session) -> None: ...
    async def save(self, session: Session) -> None: ...
    async def close(self) -> None: ...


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
        session = self._store.get(sid)
        return session if session is not None else self._new.get(sid)  # an empty session is falsy

    async def load(self, sid: str | None) -> Session | None:
        session = self.get(sid)
        if session is not None:
            self._promote(session)
        return session

    async def save(self, session: Session) -> None:
        return None

    async def close(self) -> None:
        return None

    def create(self) -> Session:
        session = Session(secrets.token_urlsafe(32))
        session.fresh = True
        self._new.put(session.id, session)
        return session

    async def rotate(self, session: Session) -> None:
        self._drop(session.id)
        session.id = secrets.token_urlsafe(32)
        session.csrf = secrets.token_urlsafe(24)
        session.fresh = False  # a sign-in or sign-out: a visitor who uses the site
        self._store.put(session.id, session)

    def sweep(self) -> int:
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
