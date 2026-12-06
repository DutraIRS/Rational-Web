"""Hot reload that keeps the page's state, in ``--dev``.

The dev supervisor restarts the app's process on each code change, and the browser reloads. Everything
the old process held in memory would be gone: the sessions (so you would be signed out), the made-up
secret key (so signed cookies would reset), and each page's state. So while the supervisor runs, the app
keeps them in a small SQLite file (:class:`DevStateStore`) instead, named by ``RATIONAL_DEV_STATE``:

* sessions and the secret key live there, so you stay signed in;
* page views save snapshots there, as with ``App(page_snapshots=...)``;
* before reloading, ``dev.js`` says which page view it showed (the ``rw_dev_page`` cookie), and the new
  process renders the page again, with the new code and that page view's state (:func:`carry_over`).

What the app configures itself (``session_store=``, ``page_snapshots=``, ``secret_key=``) is used
instead. The file is the supervisor's: it is deleted when the supervisor stops.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from typing import TYPE_CHECKING, Any

from .session import hashed_id
from .stores import PersistentSessionStore, json_serialize

if TYPE_CHECKING:
    from fastapi import Request

    from .app import App
    from .runtime import PageRuntime
    from .session import SessionBackend
    from .stores import KeyValueStore

log = logging.getLogger("rational")

DEV_STATE_ENV = "RATIONAL_DEV_STATE"  # the SQLite file, set by the dev supervisor for the app's process
CARRY_COOKIE = "rw_dev_page"  # the page view the browser showed before a hot reload (set by dev.js)
_SECRET_KEY = "rw:dev:secret"


class DevStateStore:
    """A :class:`~rational.stores.KeyValueStore` in a SQLite file, for one developer's machine.

    It outlives the process, which is the point: the next process after a code change reads what this
    one wrote. Calls block for the moment a local SQLite query takes, which is fine in development only.
    """

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = sqlite3.connect(
            path, timeout=10, isolation_level=None, check_same_thread=False
        )
        self._db.execute("CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value BLOB, expires REAL)")

    def _conn(self) -> sqlite3.Connection:
        if self._db is None:
            raise RuntimeError("the dev state store is closed")
        return self._db

    def _get(self, db: sqlite3.Connection, key: str) -> bytes | None:
        row = db.execute("SELECT value, expires FROM kv WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        if row[1] < time.time():
            db.execute("DELETE FROM kv WHERE key = ?", (key,))
            return None
        return bytes(row[0])

    def _put(self, db: sqlite3.Connection, key: str, value: bytes, ttl: int) -> None:
        db.execute("INSERT OR REPLACE INTO kv (key, value, expires) VALUES (?, ?, ?)", (key, value, time.time() + ttl))

    async def get(self, key: str) -> bytes | None:
        """The value for ``key``, or ``None`` if there is none or it expired."""
        with self._lock:
            return self._get(self._conn(), key)

    async def set(self, key: str, value: bytes, ttl: int) -> None:
        """Keep ``value`` under ``key`` for ``ttl`` seconds."""
        with self._lock:
            self._put(self._conn(), key, value, ttl)

    async def cas(self, key: str, expected: bytes | None, value: bytes, ttl: int) -> bool:
        """Set ``key`` only if it holds ``expected`` (``None``: if it is absent), atomically across processes."""
        with self._lock:
            db = self._conn()
            db.execute("BEGIN IMMEDIATE")
            try:
                if self._get(db, key) != expected:
                    db.execute("ROLLBACK")
                    return False
                self._put(db, key, value, ttl)
                db.execute("COMMIT")
                return True
            except BaseException:
                db.execute("ROLLBACK")
                raise

    async def touch(self, key: str, ttl: int) -> None:
        """Give ``key`` a new expiry ``ttl`` seconds from now, if it exists."""
        with self._lock:
            now = time.time()
            self._conn().execute("UPDATE kv SET expires = ? WHERE key = ? AND expires >= ?", (now + ttl, key, now))

    async def delete(self, key: str) -> None:
        """Remove ``key`` if it exists."""
        with self._lock:
            self._conn().execute("DELETE FROM kv WHERE key = ?", (key,))

    async def close(self) -> None:
        """Close the file (the app is stopping). It may be called more than once."""
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def secret_key(self) -> str:
        """The made-up secret key of this dev session, the same in every process the supervisor starts."""
        made = secrets.token_urlsafe(32)
        with self._lock:
            db = self._conn()
            db.execute(
                "INSERT OR IGNORE INTO kv (key, value, expires) VALUES (?, ?, ?)", (_SECRET_KEY, made.encode(), 1e12)
            )
            row = db.execute("SELECT value FROM kv WHERE key = ?", (_SECRET_KEY,)).fetchone()
        return bytes(row[0]).decode()


def dev_store() -> DevStateStore | None:
    """The dev state store when the dev supervisor runs this process; ``None`` otherwise."""
    path = os.environ.get(DEV_STATE_ENV)
    return DevStateStore(path) if path else None


def outlive_reloads(
    secret_key: str | None,
    session_store: SessionBackend | None,
    page_snapshots: KeyValueStore | None,
    session_ttl: float,
) -> tuple[str | None, SessionBackend | None, KeyValueStore | None]:
    """An app's secret key, session store and page snapshot store in debug mode: under the dev supervisor,
    those it did not configure are kept in the dev state store, so that they outlive a hot reload."""
    store = dev_store()
    if store is None:
        return secret_key, session_store, page_snapshots
    if session_store is None:
        session_store = PersistentSessionStore(store, ttl=session_ttl, serialize=dev_serialize)
    return secret_key or store.secret_key(), session_store, store if page_snapshots is None else page_snapshots


def dev_serialize(payload: dict[str, Any]) -> bytes:
    """Session data as JSON, leaving out what JSON cannot hold: in development, that is lost on a restart,
    rather than an error a production app with the default memory store would never show."""
    try:
        return json_serialize(payload)
    except TypeError:
        data = {}
        for key, value in payload["data"].items():
            with contextlib.suppress(TypeError, ValueError):
                json.dumps(value)
                data[key] = value
        return json_serialize({**payload, "data": data})


async def carry_over(app: App, runtime: PageRuntime, request: Request) -> bool:
    """Give a new page view the state of the one this browser showed before a hot reload, if it is the same
    page (route and parameters) for the same session. True if it did; its snapshot is then deleted."""
    old_id = request.cookies.get(CARRY_COOKIE)
    session = runtime.context.peek_session()
    if not (app.debug and old_id and app.resume is not None and session is not None and runtime.origin):
        return False
    try:
        raw = await app.resume.driver.get(app.resume._key(old_id))
        snap = json.loads(raw) if raw else None
    except Exception:  # a hot reload without its state is no error
        log.info("no state to carry over for page %s", old_id, exc_info=True)
        return False
    if not isinstance(snap, dict) or snap.get("sid") != hashed_id(session.id):
        return False
    if (snap.get("route"), snap.get("params")) != runtime.origin:
        return False
    runtime.page_state.update(snap.get("page_state") or {})
    runtime.restore = snap.get("components") or {}
    runtime.resuming = True
    await app.resume.forget([old_id])
    return True
