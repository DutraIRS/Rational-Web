"""A bus over PostgreSQL ``LISTEN``/``NOTIFY``, so that several workers need only the database.

``PostgresBus`` satisfies the same :class:`~rational.bus.Bus` protocol as ``RedisBus``, with the same
guarantees: messages are strings, delivery is best effort and at most once, and a message reaches every
subscribed worker, the one that published it included. It needs ``pip install "rational[postgres]"``.

**Large messages.** A notification carries less than 8,000 bytes, and a page patch can be larger. A
message that fits (and is plain text) travels as it is, so other programs can ``NOTIFY`` the same
channels. Any other message is cut into pieces of about 7,000 characters of base64, and all the pieces are
sent by one statement, so that they are delivered together when it commits. Each piece names its message
and its place in it; a subscriber puts the message together again and calls the callback once it has
every piece. This was preferred to a table that holds the payload, because it needs no table (so no
permission to create one, no migration, no clean-up job and no extra read per message). The cost is that
a message of N bytes sends about N/5,000 notifications: the bus refuses messages above
``max_message_bytes`` (16 MiB), and a subscriber that misses a piece (see below) drops that message
whole, never a part of it.

**Losing the connection.** One connection listens. When it is lost (the server restarts, the network
fails, or a ping every ``ping_interval`` seconds is not answered) the bus connects again, waiting 1
second and then longer after each failure (up to 30 seconds), and issues ``LISTEN`` again for every
channel in use. Notifications sent while the connection was down are missed: PostgreSQL keeps none for
a session that is not connected. That is what ``RedisBus`` does too, since Redis pub/sub keeps nothing for
a client that is away. A message cut into pieces that was only partly received is dropped. Because
delivery is best effort anyway, the framework always has the persisted state to read on the next request.
Publishing needs no listener and fails with the database's error while it is down; that is what the
caller sees from ``RedisBus.publish`` as well.

**SQL.** No SQL is built from a channel or a message. Channels are quoted as identifiers by asyncpg's
``LISTEN`` and handed to ``pg_notify`` as a parameter, like every payload. PostgreSQL cuts a name to 63
bytes without warning, so two long channels (rooms named after users, say) would share one: a name
longer than that is replaced by a hash of it.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from .bus import Callback, Unsubscribe
from .concurrency import cancel_and_wait

log = logging.getLogger("rational")

INSTALL = 'pip install "rational[postgres]"'

NAME_BYTES = 63  # the longest name PostgreSQL keeps
INLINE_BYTES = 7999  # a notification must be shorter than 8,000 bytes
PIECE_CHARS = 7000  # base64 characters per piece; with the header, well below the limit
PIECE_MARK = "\x01"  # first character of a piece. A message starting with it is sent as pieces too, never as it is
MAX_PARTIAL = 256  # messages in the middle of arriving, per bus: the oldest are dropped beyond it


def _import_asyncpg() -> Any:
    try:
        import asyncpg
    except ImportError as e:
        raise ImportError(f"PostgresBus needs the asyncpg package: {INSTALL}") from e
    return asyncpg


def postgres_channel(channel: str) -> str:
    """The name ``channel`` has in PostgreSQL: itself, or a hash of it when it is longer than 63 bytes.

    Raises:
        ValueError: ``channel`` is empty or has a NUL character, which PostgreSQL does not accept.
    """
    if not channel or "\x00" in channel:
        raise ValueError("a bus channel is a non-empty name without NUL characters")
    data = channel.encode()
    if len(data) <= NAME_BYTES:
        return channel
    return "rational_" + hashlib.sha256(data).hexdigest()[:40]


def frames(message: str, max_bytes: int) -> list[str]:
    """What to ``NOTIFY`` for ``message``: itself when it fits, else numbered pieces of it.

    Raises:
        ValueError: the message is larger than ``max_bytes``.
    """
    data = message.encode()
    if len(data) > max_bytes:
        raise ValueError(f"a bus message is at most {max_bytes} bytes; this one has {len(data)}")
    if len(data) <= INLINE_BYTES and not message.startswith(PIECE_MARK) and "\x00" not in message:
        return [message]
    text = base64.b64encode(data).decode("ascii")
    pieces = [text[i : i + PIECE_CHARS] for i in range(0, len(text), PIECE_CHARS)] or [""]
    ident = secrets.token_hex(8)
    return [f"{PIECE_MARK}{ident}.{n}.{len(pieces)}.{piece}" for n, piece in enumerate(pieces)]


@dataclass
class _Arriving:
    count: int
    started: float = field(default_factory=time.monotonic)
    pieces: dict[int, str] = field(default_factory=dict)


class PostgresBus:
    """PostgreSQL ``LISTEN``/``NOTIFY`` (``pip install "rational[postgres]"``).

    Pass a DSN (``postgresql://user:pass@host/db``; a SQLAlchemy URL such as ``postgresql+asyncpg://...``
    works too) or an ``asyncpg`` pool. One connection of the pool listens for as long as the bus is open, and
    publishing uses the others, so a pool needs room for at least two connections. :meth:`close` closes a
    pool created here and only gives back the connection to one passed in; that pool belongs to whoever
    created it.

    Args:
        dsn: Where the database is. Not together with ``pool``.
        pool: An ``asyncpg.Pool``. Not together with ``dsn``.

    Raises:
        ValueError: both or neither of ``dsn`` and ``pool`` are given.
        ImportError: ``dsn`` is given and ``asyncpg`` is not installed.
    """

    reconnect_delay = (
        1.0  # seconds to wait after losing the connection, before trying again (doubled after each failure)
    )
    max_reconnect_delay = 30.0
    ping_interval = 30.0  # seconds of quiet after which the listening connection is checked
    ping_timeout = 10.0
    connect_timeout = 10.0
    partial_seconds = 30.0  # how long to wait for the rest of a message that came in pieces
    max_message_bytes = 16 * 1024 * 1024
    pool_size = 5  # connections of a pool created here: one listens, the others publish

    def __init__(self, dsn: str | None = None, *, pool: Any = None) -> None:
        if (dsn is None) == (pool is None):
            raise ValueError("PostgresBus needs exactly one of dsn= and pool=")
        self._dsn = None if dsn is None else _asyncpg_dsn(dsn)
        if dsn is not None:
            _import_asyncpg()  # fail now, not at the first message
        self._pool = pool
        self._owns_pool = pool is None
        self._closed = False
        self._lock = asyncio.Lock()  # the listening connection: connecting, LISTEN and UNLISTEN
        self._pool_lock = asyncio.Lock()
        self._conn: Any = None
        self._lost = asyncio.Event()
        self._supervisor: asyncio.Task[None] | None = None
        self._callbacks: dict[str, list[Callback]] = {}  # by PostgreSQL channel name
        self._arriving: dict[tuple[str, str], _Arriving] = {}

    # -- publishing ----------------------------------------------------------------------------

    async def publish(self, channel: str, message: str) -> None:
        """Send ``message`` to every subscriber of ``channel``, in this process and in others.

        Raises:
            ValueError: the channel name is not valid, or the message is above ``max_message_bytes``.
            RuntimeError: the bus is closed.
        """
        name = postgres_channel(channel)
        pieces = frames(message, self.max_message_bytes)
        pool = await self._get_pool()
        await pool.execute("SELECT pg_notify($1, p) FROM unnest($2::text[]) AS p", name, pieces)

    async def _get_pool(self) -> Any:
        if self._closed:
            raise RuntimeError("the bus is closed")
        if self._pool is None:
            async with self._pool_lock:
                if self._pool is None:
                    asyncpg = _import_asyncpg()
                    pool = await asyncpg.create_pool(
                        self._dsn, min_size=1, max_size=self.pool_size, timeout=self.connect_timeout
                    )
                    if self._closed:  # closed while connecting
                        await pool.close()
                        raise RuntimeError("the bus is closed")
                    self._pool = pool
        return self._pool

    # -- subscribing ---------------------------------------------------------------------------

    async def subscribe(self, channel: str, callback: Callback) -> Unsubscribe:
        """Call ``callback(message)`` for each message on ``channel``. Returns an async unsubscribe.

        The subscription is in force when this returns: a message published afterwards arrives.

        Raises:
            ValueError: the channel name is not valid.
            RuntimeError: the bus is closed.
            Exception: the database could not be reached (what asyncpg raises).
        """
        name = postgres_channel(channel)
        async with self._lock:
            if self._closed:
                raise RuntimeError("the bus is closed")
            first = name not in self._callbacks
            self._callbacks.setdefault(name, []).append(callback)
            try:
                conn = await self._listening()
                if first:
                    await conn.add_listener(name, self._on_notify)
            except BaseException:  # failed or cancelled: the caller gets no unsubscribe, so leave nothing behind
                self._forget(name, callback)
                raise

        async def unsubscribe() -> None:
            async with self._lock:
                callbacks = self._callbacks.get(name, [])
                if callback not in callbacks:
                    return
                callbacks.remove(callback)
                if callbacks:
                    return
                del self._callbacks[name]
                conn = self._conn
                if conn is not None and not conn.is_closed():
                    with contextlib.suppress(Exception):  # a lost connection holds no LISTEN any more
                        await conn.remove_listener(name, self._on_notify)

        return unsubscribe

    def _forget(self, name: str, callback: Callback) -> None:
        callbacks = self._callbacks.get(name, [])
        if callback in callbacks:
            callbacks.remove(callback)
        if not callbacks:
            self._callbacks.pop(name, None)

    async def _listening(self) -> Any:
        """The listening connection, made again if it is gone. Call with the lock held."""
        conn = self._conn
        if conn is not None and _usable(conn):
            return conn
        self._conn = None
        return await self._connect()

    async def _connect(self) -> Any:
        pool = await self._get_pool()
        conn = await pool.acquire(timeout=self.connect_timeout)
        try:
            conn.add_termination_listener(lambda _closed: self._connection_lost(conn))
            for name in list(self._callbacks):
                await conn.add_listener(name, self._on_notify)
        except BaseException:
            _abandon(conn)
            raise
        self._conn = conn
        self._arriving.clear()  # the rest of a message that was arriving may have been missed
        if self._supervisor is None or self._supervisor.done():
            self._supervisor = asyncio.get_running_loop().create_task(self._supervise())
        return conn

    def _connection_lost(self, conn: Any) -> None:
        if conn is self._conn:  # not one that was given up already
            self._conn = None
            self._lost.set()

    async def _give_back(self, conn: Any) -> None:
        """Return a working listening connection to the pool, with its ``LISTEN`` undone.

        A lost one is not returned: asyncpg's pool takes it back by itself when it closes, and refuses
        any call on it afterwards.
        """
        if not _usable(conn):
            return
        with contextlib.suppress(Exception):
            for name in list(self._callbacks):
                await conn.remove_listener(name, self._on_notify)
            await self._pool.release(conn, timeout=self.connect_timeout)

    # -- keeping the connection ----------------------------------------------------------------

    async def _supervise(self) -> None:
        """Notice that the listening connection is gone and make a new one, for as long as anyone listens."""
        while True:
            await self._watch()
            delay = self.reconnect_delay
            while True:
                if not self._callbacks or self._closed:
                    await self._let_go()
                    return
                log.warning("the PostgreSQL bus lost its connection; reconnecting in %.1f seconds", delay)
                await asyncio.sleep(delay)
                try:
                    async with self._lock:
                        self._lost.clear()
                        if self._callbacks and not self._closed:
                            await self._listening()
                    break
                except Exception as e:  # noqa: BLE001 - whatever stops a connection, the next try may succeed
                    log.warning("the PostgreSQL bus could not reconnect: %s", e)
                    delay = min(delay * 2, self.max_reconnect_delay)

    async def _watch(self) -> None:
        """Return when the listening connection is lost. Quiet connections are pinged to find out."""
        while True:
            try:
                await asyncio.wait_for(self._lost.wait(), self.ping_interval)
                return
            except TimeoutError:
                pass
            conn = self._conn
            if conn is None or not _usable(conn):
                return
            try:
                await asyncio.wait_for(conn.execute("SELECT 1"), self.ping_timeout)
            except Exception:  # noqa: BLE001 - any failure of the ping means the same
                self._connection_lost(conn)  # nobody answered: whatever the connection says, it is not usable
                _abandon(conn)
                return

    async def _let_go(self) -> None:
        async with self._lock:
            conn, self._conn = self._conn, None
            if conn is not None:
                _abandon(conn)

    # -- receiving -----------------------------------------------------------------------------

    def _on_notify(self, _conn: Any, _pid: int, channel: str, payload: str) -> None:
        message = self._assemble(channel, payload) if payload.startswith(PIECE_MARK) else payload
        if message is None:
            return
        for callback in list(self._callbacks.get(channel, ())):
            try:
                callback(message)
            except Exception:
                log.exception("bus subscriber failed")

    def _assemble(self, channel: str, payload: str) -> str | None:
        """The message a piece completes, or ``None`` while pieces are missing (or this one is unusable)."""
        try:
            ident, number, count, piece = payload[1:].split(".", 3)
            index, total = int(number), int(count)
        except ValueError:
            log.warning("the PostgreSQL bus ignored a malformed piece on %s", channel)
            return None
        if not 0 <= index < total <= self.max_message_bytes // 5000 + 2:
            log.warning("the PostgreSQL bus ignored a piece out of range on %s", channel)
            return None
        key = (channel, ident)
        self._drop_stale()
        arriving = self._arriving.get(key)
        if arriving is None:
            arriving = self._arriving[key] = _Arriving(total)
            while len(self._arriving) > MAX_PARTIAL:
                del self._arriving[next(iter(self._arriving))]
        if arriving.count != total:
            return None
        arriving.pieces[index] = piece
        if len(arriving.pieces) < total:
            return None
        del self._arriving[key]
        try:
            return base64.b64decode("".join(arriving.pieces[n] for n in range(total)), validate=True).decode()
        except (binascii.Error, UnicodeDecodeError):
            log.warning("the PostgreSQL bus ignored a message it could not decode on %s", channel)
            return None

    def _drop_stale(self) -> None:
        oldest = time.monotonic() - self.partial_seconds
        for key in [key for key, arriving in self._arriving.items() if arriving.started < oldest]:
            del self._arriving[key]

    # -- closing -------------------------------------------------------------------------------

    async def close(self) -> None:
        """Stop listening and give back the connection; close the pool if it was created here. Safe to call twice."""
        if self._closed:
            return
        self._closed = True
        supervisor, self._supervisor = self._supervisor, None
        if supervisor is not None:
            await cancel_and_wait([supervisor])
        async with self._lock:
            conn, self._conn = self._conn, None
            if conn is not None:
                await self._give_back(conn)
            self._callbacks.clear()
            self._arriving.clear()
        pool, self._pool = self._pool, None
        if pool is not None and self._owns_pool:
            await pool.close()


def _usable(conn: Any) -> bool:
    try:
        return not conn.is_closed()
    except Exception:  # noqa: BLE001 - asyncpg raises once its pool has taken a lost connection back
        return False


def _abandon(conn: Any) -> None:
    """Close a connection that cannot be trusted. The pool takes it back by itself."""
    with contextlib.suppress(Exception):
        conn.terminate()


def _asyncpg_dsn(dsn: str) -> str:
    """asyncpg does not know the ``+asyncpg`` that SQLAlchemy URLs carry."""
    return dsn.replace("+asyncpg", "", 1) if dsn.startswith(("postgresql+asyncpg:", "postgres+asyncpg:")) else dsn
