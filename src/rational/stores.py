"""Persistent session stores: keep sessions outside the process (Redis, or your own driver).

What is persisted is the session's CSRF token, ``session.data`` (including the signed-in user) and
the JSON-compatible ``State(scope="session")`` values, as JSON. Never pickle: a shared store is a
trust boundary, and unpickling attacker-influenced bytes runs code. Store JSON-compatible values in
the session, or pass your own ``serialize`` and ``deserialize``.

Every write is a compare-and-swap against the record this worker last read, so workers never
overwrite each other blindly. On a conflict the store reads the record again, keeps the keys this
worker changed, takes every other key from the stored record, and retries. A record that has
disappeared was ended elsewhere (a logout, or expiry) and is never written back.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol

from .limits import NEW_VISITOR_TTL
from .redisclient import RedisBacked
from .session import Session, SessionStore, hashed_id
from .state import json_plain, values_equal

if TYPE_CHECKING:
    from sqlalchemy import MetaData

    from .app import App
    from .backend.database import Database

log = logging.getLogger("rational.session")

Serializer = Callable[[dict[str, Any]], bytes]
Deserializer = Callable[[bytes], dict[str, Any]]

MAX_CONFLICTS = 5

# Atomic in Redis: scripts run without interleaving. ARGV: expect-absent flag, expected bytes, ttl, value.
_CAS_SCRIPT = """
local current = redis.call('GET', KEYS[1])
local expected = ARGV[1] == '1' and ARGV[2] or false
if current ~= expected then return 0 end
redis.call('SET', KEYS[1], ARGV[4], 'EX', ARGV[3])
return 1
"""


def json_serialize(payload: dict[str, Any]) -> bytes:
    """Session data as JSON bytes.

    Raises ``TypeError`` if it is not JSON-serializable.
    """
    try:
        return json.dumps(payload, separators=(",", ":")).encode()
    except TypeError as e:
        raise TypeError(
            f"session data must be JSON-serializable to use a persistent store ({e}); "
            "store ids or plain values, or pass serialize=/deserialize="
        ) from e


def json_deserialize(raw: bytes) -> dict[str, Any]:
    """Session data from JSON bytes.

    Raises ``ValueError`` if they do not hold a JSON object.
    """
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("session payload is not an object")
    return value


class KeyValueStore(Protocol):
    """A small async key-value store with expiry. Keys are strings, values bytes, ``ttl`` whole seconds.

    Sessions, page snapshots, rate limits and once-only claims (:func:`claim_once`) all fit in one. Every
    worker that shares a store sees the same data: give each worker the same Redis or SQL store when the
    app runs on several.
    """

    async def get(self, key: str) -> bytes | None:
        """The value for ``key``, or ``None`` if there is none or it expired."""
        ...

    async def set(self, key: str, value: bytes, ttl: int) -> None:
        """Keep ``value`` under ``key`` for ``ttl`` seconds."""
        ...

    async def cas(self, key: str, expected: bytes | None, value: bytes, ttl: int) -> bool:
        """Atomically set ``key`` only if it currently holds ``expected`` (``None``: if it is absent)."""
        ...

    async def touch(self, key: str, ttl: int) -> None:
        """Give ``key`` a new expiry ``ttl`` seconds from now, if it exists."""
        ...

    async def delete(self, key: str) -> None:
        """Remove ``key`` if it exists."""
        ...

    async def close(self) -> None:
        """Let go of connections: the app is stopping. It may be called more than once."""
        ...


SessionDriver = KeyValueStore  # its earlier name


async def claim_once(store: KeyValueStore, key: str, ttl: float) -> bool:
    """True for the first caller of ``key`` within ``ttl`` seconds, among every worker that shares ``store``."""
    return await store.cas(key, None, b"1", max(1, math.ceil(ttl)))


async def count_up(store: KeyValueStore, key: str, ttl: float, *, by: int = 1, most: int | None = None) -> int:
    """Add ``by`` to the counter ``key``, which every worker that shares ``store`` sees, and return the new count.

    A count that would pass ``most`` is returned but not stored: calls refused in a flood then cost the
    store one read each.
    """
    for _ in range(50):  # compare-and-swap: lose a race with another worker, read and try again
        raw = await store.get(key)
        count = int(raw or 0) + by
        if most is not None and count > most:
            return count
        if await store.cas(key, raw, str(count).encode(), max(1, math.ceil(ttl))):
            return count
    raise RuntimeError(f"could not update the counter {key!r}")


def store_for(app: App, store: KeyValueStore | None) -> KeyValueStore:
    """``store``, or by default the app's persistent session store's, or this process's memory without one.

    Raises ``TypeError`` for a job store, which is easy to pass by mistake.
    """
    if store is None:
        return app.sessions.driver if isinstance(app.sessions, PersistentSessionStore) else MemorySessionDriver()
    if not hasattr(store, "cas"):
        raise TypeError(
            f"store= takes a key-value store, such as RedisSessionDriver(url=...), not {type(store).__name__}; "
            "leave it out to use the app's persistent session store"
        )
    return store


class TableSetup:
    """Creates a store's tables, if they are missing, the first time it is awaited: ``await setup()``."""

    def __init__(self, db: Database, metadata: MetaData) -> None:
        self.db = db
        self.metadata = metadata
        self.done = False
        self._lock = asyncio.Lock()

    async def __call__(self) -> None:
        """Create the tables, once in this process."""
        if self.done:
            return
        from sqlalchemy.exc import DBAPIError

        async with self._lock:
            tries = 0 if self.done else 5
            for left in reversed(range(tries)):
                try:
                    async with self.db.engine.begin() as conn:
                        await conn.run_sync(self.metadata.create_all)  # only the missing ones
                    break
                except DBAPIError:  # another worker is creating them too: look again at what is missing
                    if not left:
                        raise
                    await asyncio.sleep(0.05)
            self.done = True


class MemorySessionDriver:
    """An in-process driver, mainly for tests and for sharing a store between apps in one process."""

    def __init__(self) -> None:
        self._items: dict[str, tuple[float, bytes]] = {}
        self._writes = 0

    def _sweep(self) -> None:
        """Drop expired items now and then, so keys that are never read again do not pile up."""
        self._writes += 1
        if self._writes % 1000 == 0:
            now = time.monotonic()
            self._items = {k: v for k, v in self._items.items() if v[0] >= now}

    async def get(self, key: str) -> bytes | None:
        """The value for ``key``, or ``None`` if there is none or it expired."""
        entry = self._items.get(key)
        if entry is None:
            return None
        if entry[0] < time.monotonic():
            del self._items[key]
            return None
        return entry[1]

    async def set(self, key: str, value: bytes, ttl: int) -> None:
        """Keep ``value`` under ``key`` for ``ttl`` seconds."""
        self._sweep()
        self._items[key] = (time.monotonic() + ttl, value)

    async def cas(self, key: str, expected: bytes | None, value: bytes, ttl: int) -> bool:
        """Set ``key`` only if it currently holds ``expected`` (``None``: if it is absent or expired)."""
        if await self.get(key) != expected:
            return False
        self._sweep()
        self._items[key] = (time.monotonic() + ttl, value)
        return True

    async def touch(self, key: str, ttl: int) -> None:
        """Give ``key`` a new expiry ``ttl`` seconds from now, if it exists."""
        entry = self._items.get(key)
        if entry is None:
            return
        if entry[0] < time.monotonic():  # expired, not yet swept: gone, as in the SQL and Redis drivers
            del self._items[key]
            return
        self._items[key] = (time.monotonic() + ttl, entry[1])

    async def delete(self, key: str) -> None:
        """Remove ``key`` if it exists."""
        self._items.pop(key, None)

    async def close(self) -> None:
        """Nothing to release: the items live in this process."""

    def __len__(self) -> int:
        return len(self._items)


class RedisSessionDriver(RedisBacked):
    """Redis through ``redis.asyncio`` (``pip install "rational[redis]"``).

    Pass a URL (``"redis://localhost:6379/0"``) or an existing ``redis.asyncio.Redis`` client
    created without ``decode_responses``.
    """

    async def get(self, key: str) -> bytes | None:
        """The value for ``key``, or ``None`` if there is none."""
        value = await self.client.get(key)
        return None if value is None else bytes(value)

    async def set(self, key: str, value: bytes, ttl: int) -> None:
        """Keep ``value`` under ``key`` for ``ttl`` seconds."""
        await self.client.set(key, value, ex=ttl)

    async def cas(self, key: str, expected: bytes | None, value: bytes, ttl: int) -> bool:
        """Set ``key`` only if it currently holds ``expected`` (``None``: if it is absent), in one Redis step."""
        absent = expected is None
        flag, compare = ("0", b"") if absent else ("1", expected)
        return bool(await self.client.eval(_CAS_SCRIPT, 1, key, flag, compare, ttl, value))

    async def touch(self, key: str, ttl: int) -> None:
        """Give ``key`` a new expiry ``ttl`` seconds from now, if it exists."""
        await self.client.expire(key, ttl)

    async def delete(self, key: str) -> None:
        """Remove ``key`` if it exists."""
        await self.client.delete(key)


class SQLSessionDriver:
    """Sessions and page snapshots in a SQL database, through SQLAlchemy (``pip install "rational[db]"``).

    Postgres in production (``postgresql+asyncpg://...``, plus ``pip install asyncpg``) or SQLite, the
    two its tests run against; others SQLAlchemy supports should work. Pass a URL or a
    :class:`~rational.backend.database.Database`. The table is created on first use. Compare-and-swap
    is a single guarded ``UPDATE``, so it holds across every worker and server.
    """

    def __init__(self, database: str | Database, *, table: str = "rational_sessions") -> None:
        try:
            from sqlalchemy import Column, Float, LargeBinary, MetaData, String, Table
        except ImportError as e:
            raise ImportError("SQLSessionDriver needs SQLAlchemy: pip install 'rational[db]'") from e
        from .backend.database import Database

        self._owns_db = isinstance(database, str)  # a Database passed in belongs to whoever made it
        self.db = Database(database) if isinstance(database, str) else database
        self.table = Table(
            table,
            MetaData(),
            Column("key", String(255), primary_key=True),
            Column("value", LargeBinary, nullable=False),
            Column("expires", Float(precision=53), nullable=False, index=True),  # to the second, in Unix time
        )
        self._setup = TableSetup(self.db, self.table.metadata)
        self._writes = 0

    async def get(self, key: str) -> bytes | None:
        """The value for ``key``, or ``None`` if there is none or its row expired."""
        from sqlalchemy import select

        await self._setup()
        t = self.table
        async with self.db.engine.connect() as conn:
            row = (await conn.execute(select(t.c.value).where(t.c.key == key, t.c.expires > time.time()))).first()
        return None if row is None else bytes(row[0])

    async def set(self, key: str, value: bytes, ttl: int) -> None:
        """Keep ``value`` under ``key`` for ``ttl`` seconds: update its row, or insert one."""
        from sqlalchemy import insert, update
        from sqlalchemy.exc import IntegrityError

        await self._setup()
        t, expires = self.table, time.time() + ttl
        for attempt in range(3):  # a concurrent first write of the same key may win the insert: update then
            try:
                async with self.db.engine.begin() as conn:
                    done = await conn.execute(update(t).where(t.c.key == key).values(value=value, expires=expires))
                    if done.rowcount == 0:
                        await conn.execute(insert(t).values(key=key, value=value, expires=expires))
                break
            except IntegrityError:
                if attempt == 2:
                    raise
        await self._swept()

    async def cas(self, key: str, expected: bytes | None, value: bytes, ttl: int) -> bool:
        """Set ``key`` only if it holds ``expected`` (``None``: if absent or expired), in one transaction."""
        from sqlalchemy import insert, update
        from sqlalchemy.exc import IntegrityError

        await self._setup()
        t, now = self.table, time.time()
        try:
            async with self.db.engine.begin() as conn:
                if expected is None:  # only if absent: take over an expired row, else insert
                    stale = t.c.expires <= now
                    done = await conn.execute(
                        update(t).where(t.c.key == key, stale).values(value=value, expires=now + ttl)
                    )
                    if done.rowcount == 0:
                        await conn.execute(insert(t).values(key=key, value=value, expires=now + ttl))
                else:
                    current = update(t).where(t.c.key == key, t.c.value == expected, t.c.expires > now)
                    swapped = await conn.execute(current.values(value=value, expires=now + ttl))
                    if swapped.rowcount != 1:
                        return False
        except IntegrityError:  # the key exists and is live
            return False
        await self._swept()
        return True

    async def touch(self, key: str, ttl: int) -> None:
        """Give ``key`` a new expiry ``ttl`` seconds from now, if its row exists and has not expired."""
        from sqlalchemy import update

        await self._setup()
        t, now = self.table, time.time()
        async with self.db.engine.begin() as conn:
            await conn.execute(update(t).where(t.c.key == key, t.c.expires > now).values(expires=now + ttl))

    async def delete(self, key: str) -> None:
        """Remove the row of ``key`` if it exists."""
        from sqlalchemy import delete

        await self._setup()
        async with self.db.engine.begin() as conn:
            await conn.execute(delete(self.table).where(self.table.c.key == key))

    async def close(self) -> None:
        """Close the database's connections if it was created here (from a URL)."""
        if self._owns_db:
            self._owns_db = False
            await self.db.dispose()

    async def _swept(self) -> None:
        """Delete expired rows now and then; nothing reads them, but they take space."""
        from sqlalchemy import delete

        self._writes += 1
        if self._writes % 500 == 0:
            try:
                async with self.db.engine.begin() as conn:
                    await conn.execute(delete(self.table).where(self.table.c.expires <= time.time()))
            except Exception:  # the write this follows is done; the next sweep tries again
                log.exception("could not delete expired sessions")


def _row_id(record: bytes) -> str:
    """The key of a job's row. A record names its job and attempt, so no two are the same."""
    return hashlib.sha256(record).hexdigest()


class SQLJobStore:
    """Jobs and schedules in a SQL database, through SQLAlchemy (``pip install "rational[db]"``).

    Postgres in production (``postgresql+asyncpg://...``, plus ``pip install asyncpg``) or SQLite, the
    two its tests run against; others SQLAlchemy supports should work. Pass a URL or a
    :class:`~rational.backend.database.Database` — the app's own one usually, so a Postgres-only
    deployment needs nothing else. Its tables (``rational_jobs``, and the key-value table that backs
    ``once``) are created on first use and start with ``rational_``, so the migrations of the app's
    own tables leave them alone.

    ``claim`` leases the job due first in one ``UPDATE ... RETURNING``, with ``FOR UPDATE SKIP LOCKED``
    on Postgres, so workers on several servers never take the same job. ``release`` deletes the claimed
    record and queues the retry in the same transaction, so a worker that dies between the two steps
    either finished the job or left it queued.
    """

    def __init__(
        self, database: str | Database, *, table: str = "rational_jobs", keys_table: str = "rational_job_keys"
    ) -> None:
        try:
            from sqlalchemy import Column, Float, LargeBinary, MetaData, String, Table
        except ImportError as e:
            raise ImportError("SQLJobStore needs SQLAlchemy: pip install 'rational[db]'") from e
        from .backend.database import Database

        self._owns_db = isinstance(database, str)  # a Database passed in belongs to whoever made it
        self.db = Database(database) if isinstance(database, str) else database
        self.table = Table(
            table,
            MetaData(),
            Column("id", String(64), primary_key=True),  # a hash of the record: how release() finds its row
            Column("record", LargeBinary, nullable=False),
            Column("due", Float(precision=53), nullable=False, index=True),  # to the second, in Unix time
            Column("leased_until", Float(precision=53)),  # NULL while the job waits for a worker
        )
        # Schedules claim their slot once per interval through the same small key-value table that rate
        # limits and once-only claims use elsewhere (compare-and-swap on one row per key).
        self._keys = SQLSessionDriver(self.db, table=keys_table)
        self._setup = TableSetup(self.db, self.table.metadata)

    async def push(self, record: bytes, due: float) -> None:
        """Queue ``record`` to become due at time ``due``."""
        from sqlalchemy import insert

        await self._setup()
        async with self.db.engine.begin() as conn:
            await conn.execute(insert(self.table).values(id=_row_id(record), record=record, due=due, leased_until=None))

    async def claim(self, now: float, lease: float) -> bytes | None:
        """Lease the job due first for ``lease`` seconds; ``None`` if none is due."""
        from sqlalchemy import or_, select, update

        await self._setup()
        t = self.table
        due = select(t.c.id).where(t.c.due <= now, or_(t.c.leased_until.is_(None), t.c.leased_until < now))
        due = due.order_by(t.c.due).limit(1)
        if (
            self.db.engine.dialect.name == "postgresql"
        ):  # a worker on another server may be claiming the same row right now
            due = due.with_for_update(skip_locked=True)
        claim = update(t).where(t.c.id == due.scalar_subquery()).values(leased_until=now + lease).returning(t.c.record)
        async with self.db.engine.begin() as conn:
            row = (await conn.execute(claim)).first()
        return None if row is None else bytes(row[0])

    async def release(self, record: bytes, retry: bytes | None = None, due: float = 0.0) -> None:
        """Finish a leased job. With ``retry``, queue that record to become due at ``due``, in one transaction."""
        from sqlalchemy import delete, insert

        await self._setup()
        t = self.table
        async with self.db.engine.begin() as conn:
            await conn.execute(delete(t).where(t.c.id == _row_id(record)))
            if retry is not None:
                await conn.execute(insert(t).values(id=_row_id(retry), record=retry, due=due))

    async def renew(self, record: bytes, until: float) -> None:
        """Make the lease of a claimed job last until ``until`` (only if it still has one)."""
        from sqlalchemy import update

        await self._setup()
        t = self.table
        async with self.db.engine.begin() as conn:
            held = (t.c.id == _row_id(record)) & t.c.leased_until.is_not(None)
            await conn.execute(update(t).where(held).values(leased_until=until))

    async def once(self, key: str, ttl: float) -> bool:
        """True for the first caller of ``key`` within ``ttl`` seconds, across every worker."""
        return await claim_once(self._keys, key, ttl)

    async def close(self) -> None:
        """Close the database's connections if it was created here (from a URL)."""
        await self._keys.close()  # holds the same database, and owns it only if this store does
        if self._owns_db:
            self._owns_db = False
            await self.db.dispose()


class _Record(NamedTuple):
    n: int  # write counter: every write of a record bumps it, so equal bytes mean the same write
    csrf: str
    data: dict[str, Any]
    state: dict[str, Any]
    started_at: float | None = None  # missing in records of versions before 0.7


def _merge(base: dict[str, Any], ours: dict[str, Any], theirs: dict[str, Any]) -> dict[str, Any]:
    """Three-way merge: keys changed in ``ours`` since ``base`` win, the others follow ``theirs``."""
    merged = dict(theirs)
    for key in base.keys() - ours.keys():
        merged.pop(key, None)  # deleted here
    merged.update({k: v for k, v in ours.items() if k not in base or not values_equal(base[k], v)})  # changed here
    return merged


class PersistentSessionStore(SessionStore):
    """A ``SessionBackend`` that persists sessions in a :class:`KeyValueStore` (its driver).

    Sessions are cached in process memory (up to ``max_local``), and each request reads its record
    from the driver (one round trip), so a change made on another worker is seen, and a logout
    elsewhere ends the session here too. A session is written once when the request finishes, and
    only if it changed. Match ``ttl`` to ``App(session_ttl=...)`` so the cookie and the record
    expire together. A first-time visitor's record is kept for an hour (``NEW_VISITOR_TTL``) until the
    browser comes back with the cookie, so anonymous requests cannot fill the store for a whole day.
    """

    def __init__(
        self,
        driver: KeyValueStore,
        *,
        ttl: float = 60 * 60 * 24,
        prefix: str = "rational:session:",
        max_local: int = 100_000,
        serialize: Serializer = json_serialize,
        deserialize: Deserializer = json_deserialize,
    ) -> None:
        super().__init__(ttl=ttl, max_items=max_local)
        self.driver = driver
        self.ttl = int(ttl)
        self.prefix = prefix
        self.serialize = serialize
        self.deserialize = deserialize

    async def close(self) -> None:
        """Close the driver."""
        await self.driver.close()

    def _key(self, sid: str) -> str:
        return self.prefix + hashed_id(sid)  # a copy of the store (a backup, say) holds no usable session ids

    async def load(self, sid: str | None) -> Session | None:
        """The session with this id, or ``None`` if it ended or expired. Changes made by other workers are merged in."""
        if not sid:
            return None
        raw = await self.driver.get(self._key(sid))
        cached = self.get(sid)  # looked up after the read, so two loads of one id share one object
        if cached is None:
            return None if raw is None else self._load_new(sid, raw)
        if raw is None:
            if cached.synced is None:
                return cached  # created here and not written yet
            self._drop(sid)  # ended elsewhere (a logout) or expired
            return None
        if raw != cached.synced:
            async with cached.lock:  # never change a session under a running handler
                if cached.id != sid or not self._adopt(cached, raw):  # rotated meanwhile, or unreadable
                    self._drop(sid)
                    return None
        if cached.fresh:
            self._promote(cached)
            cached.touched_at = None  # the next save renews the record for the whole TTL
        return cached

    def _load_new(self, sid: str, raw: bytes) -> Session | None:
        session = Session(sid)
        session.saved_revision = session.revision  # loaded, not created: nothing of its own to write
        if not self._adopt(session, raw):
            return None
        self._store.put(sid, session)
        return session

    async def rotate(self, session: Session) -> None:
        """A new id and CSRF token. The old record is deleted now; ``save`` writes the new one.

        A worker still holding the old id cannot write it back: its compare-and-swap finds the
        record gone, and it drops the session instead.
        """
        await self.driver.delete(self._key(session.id))
        session.synced, session.version, session.saved_revision = None, 0, -1
        await super().rotate(session)

    async def save(self, session: Session) -> None:
        """Write the session if it changed, merging in other workers' changes; else renew its expiry now and then."""
        if session.saved_revision == session.revision:
            if session.touched_at is None or time.monotonic() - session.touched_at > self.ttl / 4:
                await self.driver.touch(self._key(session.id), self._ttl(session))  # reads keep a session alive too
                session.touched_at = time.monotonic()
            return
        for _ in range(MAX_CONFLICTS):
            if await self._write(session):
                if self.on_saved is not None:
                    await self.on_saved(session)
                return
            raw = await self.driver.get(self._key(session.id))
            if raw is None or not self._adopt(session, raw):
                self._drop(session.id)  # ended elsewhere: never write it back
                return
        log.warning("a session changed on other workers %d times while saving; will retry next time", MAX_CONFLICTS)

    async def _write(self, session: Session) -> bool:
        """Compare-and-swap the record; False if it changed since this worker last read or wrote it."""
        raw = self.serialize(
            {
                "n": session.version + 1,
                "csrf": session.csrf,
                "at": session.started_at,
                "data": session.data,
                "state": {k: v for k, v in session.state.items() if json_plain(v)},
            }
        )
        if not await self.driver.cas(self._key(session.id), session.synced, raw, self._ttl(session)):
            return False
        session.synced, session.version = raw, session.version + 1
        session.saved_revision, session.touched_at = session.revision, time.monotonic()
        return True

    def _ttl(self, session: Session) -> int:
        """How long the record lives: an hour for a first-time visitor, until the browser comes back."""
        return min(self.ttl, NEW_VISITOR_TTL) if session.fresh else self.ttl

    def _adopt(self, session: Session, raw: bytes) -> bool:
        """Merge the stored record ``raw`` into ``session``, keeping changes not written yet.

        Returns False if the record is unreadable.
        """
        try:
            record = self._decode(raw)
            base = self._decode(session.synced) if session.synced is not None else _Record(0, "", {}, {})
        except Exception:
            log.warning("discarding an unreadable session record", exc_info=True)
            return False
        if record.n <= session.version:
            return True  # an older read than what this worker holds
        unwritten = session.saved_revision != session.revision
        session.data = _merge(base.data, session.data, record.data)
        session.state = _merge(base.state, session.state, record.state)  # local-only values are kept
        session.csrf, session.version, session.synced = record.csrf, record.n, raw
        session.started_at = record.started_at or session.started_at
        session.bump()  # pages of this worker that show session data render again
        if not unwritten:
            session.saved_revision = session.revision
        return True

    def _decode(self, raw: bytes) -> _Record:
        payload = self.deserialize(raw)
        state, started_at = dict(payload.get("state") or {}), payload.get("at")
        return _Record(int(payload["n"]), str(payload["csrf"]), dict(payload["data"]), state, started_at)
