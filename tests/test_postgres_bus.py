"""PostgresBus against a fake asyncpg that follows the server's rules, and a real server (RATIONAL_TEST_POSTGRES)."""

import asyncio
import json
import os
import sys
import uuid

import pytest

import rational.postgresbus as postgresbus
from rational import PostgresBus
from rational.postgresbus import INLINE_BYTES, PIECE_MARK, frames, postgres_channel
from rational.stores import MemorySessionDriver

from .test_bus import eventually, worker
from .test_live_session import handler_of
from .test_push import Raw

REAL = os.environ.get("RATIONAL_TEST_POSTGRES")


# -- a fake asyncpg ----------------------------------------------------------------------------


class FakeServer:
    """What the bus can see of PostgreSQL: notifications, the limits on them, and connections that die."""

    def __init__(self):
        self.connections: list[FakeConnection] = []
        self.down = False
        self.sql: list[tuple[str, tuple]] = []
        self.notified: list[tuple[str, str]] = []

    def notify(self, channel, payload):
        if len(channel.encode()) > 63:
            raise ValueError("channel name too long")
        if len(payload.encode()) >= 8000:
            raise ValueError("payload string too long")
        if "\x00" in payload:
            raise ValueError("a string cannot contain NUL")
        self.notified.append((channel, payload))
        for conn in self.connections:
            if not conn.closed and channel in conn.listeners:
                for callback in conn.listeners[channel]:
                    asyncio.get_running_loop().call_soon(callback, conn, 1, channel, payload)

    def kill(self, conn):
        """The server went away: the connection is closed and says so."""
        conn.closed = True
        conn.taken_back = True  # asyncpg's pool takes a connection back when it closes
        for callback in conn.on_terminated:
            asyncio.get_running_loop().call_soon(callback, conn)


class FakeConnection:
    def __init__(self, server):
        self.server, self.closed, self.hangs, self.taken_back = server, False, False, False
        self.listeners: dict[str, list] = {}
        self.on_terminated = []
        self.listened = []  # every LISTEN this connection sent

    def is_closed(self):
        if self.taken_back:
            raise RuntimeError("cannot call Connection.is_closed(): connection has been released back to the pool")
        return self.closed

    def terminate(self):
        if not self.closed:
            self.server.kill(self)

    def add_termination_listener(self, callback):
        self.on_terminated.append(callback)

    async def add_listener(self, channel, callback):
        if self.closed:
            raise ConnectionError("the connection is closed")
        if channel not in self.listeners:
            self.listened.append(channel)
            self.listeners[channel] = []
        if callback not in self.listeners[channel]:  # a set, as in asyncpg
            self.listeners[channel].append(callback)

    async def remove_listener(self, channel, callback):
        if channel in self.listeners and callback in self.listeners[channel]:
            self.listeners[channel].remove(callback)
            if not self.listeners[channel]:
                del self.listeners[channel]

    async def execute(self, sql, *args):
        if self.hangs:
            await asyncio.Event().wait()
        return "SELECT 1"


class FakePool:
    def __init__(self, server):
        self.server, self.closed = server, False
        self.released = []

    async def execute(self, sql, *args):
        if self.server.down:
            raise ConnectionError("the server is down")
        self.server.sql.append((sql, args))
        channel, pieces = args
        for piece in pieces:
            self.server.notify(channel, piece)

    async def acquire(self, timeout=None):
        if self.server.down:
            raise ConnectionError("the server is down")
        conn = FakeConnection(self.server)
        self.server.connections.append(conn)
        return conn

    async def release(self, conn, timeout=None):
        self.released.append(conn)
        assert not conn.listeners, "asyncpg warns about a connection released with a LISTEN"
        conn.listeners.clear()  # the pool does UNLISTEN * when it takes a connection back

    async def close(self):
        self.closed = True


@pytest.fixture
def server():
    return FakeServer()


def fake_bus(server, **options):
    bus = PostgresBus(pool=FakePool(server))
    for name, value in options.items():
        setattr(bus, name, value)
    return bus


CASES = ["fake"] + (["real"] if REAL else [])


@pytest.fixture(params=CASES)
async def make_bus(request, server):
    """Makes buses that share a database, as workers do, and closes them when the test is over."""
    made = []

    def make():
        bus = fake_bus(server) if request.param == "fake" else PostgresBus(REAL)
        made.append(bus)
        return bus

    yield make
    for bus in made:
        await bus.close()


@pytest.fixture
def bus(make_bus):
    return make_bus()


def channel_name():
    return f"test:{uuid.uuid4().hex}"


# -- the protocol ------------------------------------------------------------------------------


async def test_delivers_to_subscribers_until_they_unsubscribe(bus):
    channel, got = channel_name(), []
    off = await bus.subscribe(channel, got.append)
    await bus.publish(channel, "one")
    await bus.publish(channel_name(), "ignored")
    await eventually(lambda: got == ["one"])
    await off()
    await off()  # twice is harmless
    await bus.publish(channel, "two")
    await asyncio.sleep(0.1)
    assert got == ["one"]


async def test_a_publish_right_after_subscribe_arrives(bus):
    channel, got = channel_name(), []
    await bus.subscribe(channel, got.append)
    await bus.publish(channel, "first")
    await eventually(lambda: got == ["first"])


async def test_every_worker_hears_a_message_the_one_that_sent_it_too(make_bus):
    a, b = make_bus(), make_bus()
    channel, heard_a, heard_b = channel_name(), [], []
    await a.subscribe(channel, heard_a.append)
    await b.subscribe(channel, heard_b.append)
    await a.publish(channel, "hi")
    await eventually(lambda: heard_a == ["hi"] and heard_b == ["hi"])
    await a.close()
    await b.close()


async def test_two_subscribers_to_one_channel_share_one_listen(bus):
    channel, one, two = channel_name(), [], []
    off_one = await bus.subscribe(channel, one.append)
    await bus.subscribe(channel, two.append)
    await off_one()
    await bus.publish(channel, "x")
    await eventually(lambda: two == ["x"])
    assert one == []


async def test_a_failing_subscriber_does_not_stop_the_others(bus):
    channel, got = channel_name(), []

    def bad(_):
        raise RuntimeError("boom")

    await bus.subscribe(channel, bad)
    await bus.subscribe(channel, got.append)
    await bus.publish(channel, "x")
    await eventually(lambda: got == ["x"])


async def test_the_same_text_twice_is_delivered_twice(bus):
    channel, got = channel_name(), []
    await bus.subscribe(channel, got.append)
    await bus.publish(channel, "same")
    await bus.publish(channel, "same")
    await eventually(lambda: got == ["same", "same"])


# -- large and odd messages --------------------------------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        "",
        "plain",
        "é" * 3999,  # 7,998 bytes: still one notification
        "a" * INLINE_BYTES,
        "a" * (INLINE_BYTES + 1),  # the first size that cannot travel as it is
        "é" * 4000,
        '{"patches": "' + "<p>x</p>" * 50_000 + '"}',  # 400 KB, far above the limit
        "ünï©ødé 😀 " * 20_000,
        "has a NUL \x00 inside",
        PIECE_MARK + "starts like a piece",
        PIECE_MARK,
    ],
    ids=lambda m: f"{len(m.encode())}-bytes",
)
async def test_any_message_arrives_whole(bus, message):
    channel, got = channel_name(), []
    await bus.subscribe(channel, got.append)
    await bus.publish(channel, message)
    await eventually(lambda: got == [message], timeout=10)


async def test_pieces_from_two_messages_at_once_do_not_mix(make_bus):
    a, b, listener = make_bus(), make_bus(), make_bus()
    channel, got = channel_name(), []
    await listener.subscribe(channel, got.append)
    one, two = "1" * 100_000, "2" * 100_000
    await asyncio.gather(a.publish(channel, one), b.publish(channel, two))
    await eventually(lambda: sorted(got) == [one, two], timeout=10)
    for each in (a, b, listener):
        await each.close()


def test_a_message_that_fits_is_sent_as_it_is_and_others_in_pieces():
    assert frames("hello", 100) == ["hello"]
    assert len(frames("a" * INLINE_BYTES, 10_000)) == 1
    pieces = frames("a" * (INLINE_BYTES + 1), 10_000)
    assert len(pieces) == 2 and all(p.startswith(PIECE_MARK) and len(p.encode()) < 8000 for p in pieces)
    big = frames("é" * 1_000_000, 10_000_000)
    assert all(len(p.encode()) < 8000 for p in big)
    assert len({p.split(".")[0] for p in big}) == 1  # one message id


def test_a_message_above_the_cap_is_refused():
    with pytest.raises(ValueError, match="at most 10 bytes"):
        frames("x" * 11, 10)


async def test_publish_refuses_a_message_above_the_cap(server):
    bus = fake_bus(server, max_message_bytes=1000)
    with pytest.raises(ValueError, match="at most 1000"):
        await bus.publish("c", "x" * 1001)
    assert server.notified == []
    await bus.close()


async def test_the_pieces_of_a_message_go_out_in_one_statement(server):
    bus = fake_bus(server)
    await bus.publish("c", "x" * 50_000)
    assert len(server.sql) == 1 and len(server.notified) > 1
    await bus.close()


# -- channel names and SQL ---------------------------------------------------------------------


def test_a_short_name_is_kept_and_a_long_one_is_replaced_by_a_hash():
    assert postgres_channel("rational:sessions") == "rational:sessions"
    assert postgres_channel("é" * 31) == "é" * 31  # 62 bytes
    long_one, other = "rational:room:" + "a" * 100, "rational:room:" + "a" * 101
    assert len(postgres_channel(long_one).encode()) <= 63
    assert postgres_channel(long_one) != postgres_channel(other)
    assert postgres_channel(long_one) == postgres_channel(long_one)


@pytest.mark.parametrize("name", ["", "a\x00b"])
def test_a_channel_name_postgres_rejects_is_refused_early(name):
    with pytest.raises(ValueError, match="non-empty"):
        postgres_channel(name)


async def test_long_channels_that_start_alike_do_not_hear_each_other(bus):
    prefix = "rational:room:" + "x" * 80
    first, second = [], []
    await bus.subscribe(prefix + "1", first.append)
    await bus.subscribe(prefix + "2", second.append)
    await bus.publish(prefix + "1", "for one")
    await eventually(lambda: first == ["for one"])
    await asyncio.sleep(0.1)
    assert second == []


HOSTILE = ['a"; DROP TABLE victim; --', "x'); DROP TABLE victim; --", 'q"uote', "back\\slash", "ünï:cødé", "UPPER Case"]


@pytest.mark.parametrize("name", HOSTILE)
async def test_a_hostile_name_or_message_is_only_ever_data(bus, name):
    got = []
    await bus.subscribe(name, got.append)
    await bus.publish(name, name)  # as the message too
    await bus.publish(name, "'); DROP TABLE victim; --" * 400)  # and large
    await eventually(lambda: len(got) == 2, timeout=5)
    assert got[0] == name


async def test_nothing_is_built_from_a_name_or_a_message(server):
    """The statement is the same text for every channel and message: they travel as parameters."""
    bus = fake_bus(server)
    await bus.publish('x"; DROP TABLE victim; --', "'); DROP TABLE victim; --")
    await bus.publish("other", "text")
    assert len({sql for sql, _ in server.sql}) == 1
    assert 'x"; DROP' not in server.sql[0][0] and "victim" not in server.sql[0][0]
    assert server.sql[0][1][0] == 'x"; DROP TABLE victim; --'
    await bus.close()


@pytest.mark.skipif(not REAL, reason="needs RATIONAL_TEST_POSTGRES")
async def test_a_hostile_name_does_not_touch_the_database():
    import asyncpg

    conn = await asyncpg.connect(REAL.replace("+asyncpg", ""))
    await conn.execute("CREATE TEMP TABLE victim (n int)")  # visible to this session only, so a hit needs it
    await conn.close()
    bus = PostgresBus(REAL)
    try:
        for name in HOSTILE:
            got = []
            await bus.subscribe(name, got.append)
            await bus.publish(name, "x")
            await eventually(lambda got=got: got == ["x"])
        checker = await asyncpg.connect(REAL.replace("+asyncpg", ""))
        assert await checker.fetchval("SELECT count(*) FROM pg_tables WHERE tablename = 'victim'") == 0
        await checker.close()
    finally:
        await bus.close()


# -- pieces that never complete ----------------------------------------------------------------


def piece(ident, index, count, text="QQ=="):
    return f"{PIECE_MARK}{ident}.{index}.{count}.{text}"


async def test_a_message_missing_a_piece_is_dropped_whole(server):
    bus = fake_bus(server)
    got = []
    await bus.subscribe("c", got.append)
    bus._on_notify(None, 1, "c", piece("m1", 2, 3, "R0hJ"))  # pieces may arrive in any order
    bus._on_notify(None, 1, "c", piece("m1", 0, 3, "QUJD"))
    assert got == []  # one piece is still missing: nothing is delivered
    bus._on_notify(None, 1, "c", piece("m1", 1, 3, "REVG"))
    assert got == ["ABCDEFGHI"]
    await bus.close()


async def test_a_reconnect_forgets_messages_that_were_arriving(server):
    bus = fake_bus(server, reconnect_delay=0.01)
    got = []
    await bus.subscribe("c", got.append)
    bus._on_notify(None, 1, "c", piece("m1", 0, 2, "QUJD"))
    server.kill(server.connections[0])
    await eventually(lambda: len(server.connections) == 2)
    assert bus._arriving == {}  # the other piece may have gone by while nobody listened
    await bus.close()


async def test_pieces_that_can_not_be_joined_are_ignored(server):
    bus = fake_bus(server)
    got = []
    await bus.subscribe("c", got.append)
    for payload in [
        PIECE_MARK + "garbage",
        piece("a", "x", 2),
        piece("a", 5, 2),  # out of range
        piece("a", -1, 2),
        piece("a", 0, 10**9),  # more pieces than the cap allows
        piece("b", 0, 1, "!!not base64!!"),
        piece("c", 0, 1, "/w=="),  # base64 of a byte that is not UTF-8
    ]:
        bus._on_notify(None, 1, "c", payload)
    assert got == [] and len(bus._arriving) <= 1  # only "a" with its 2 pieces may still be waiting
    await bus.close()


async def test_the_rest_of_a_message_that_never_comes_is_forgotten(server):
    bus = fake_bus(server, partial_seconds=0)
    await bus.subscribe("c", print)
    bus._on_notify(None, 1, "c", piece("old", 0, 2))
    await asyncio.sleep(0.05)  # more than a tick of the clock: 16 ms on Windows before Python 3.13
    bus._on_notify(None, 1, "c", piece("new", 0, 2))
    assert [ident for _, ident in bus._arriving] == ["new"]
    await bus.close()


async def test_messages_in_the_middle_of_arriving_are_capped(server):
    bus = fake_bus(server)
    await bus.subscribe("c", print)
    for n in range(postgresbus.MAX_PARTIAL + 50):
        bus._on_notify(None, 1, "c", piece(f"m{n}", 0, 2))
    assert len(bus._arriving) == postgresbus.MAX_PARTIAL
    assert ("c", "m0") not in bus._arriving and ("c", f"m{postgresbus.MAX_PARTIAL + 49}") in bus._arriving
    await bus.close()


# -- losing the connection ---------------------------------------------------------------------


async def test_a_lost_connection_is_made_again_and_listened_on_again(server):
    bus = fake_bus(server, reconnect_delay=0.01)
    got = []
    await bus.subscribe("a", got.append)
    await bus.subscribe("b", got.append)
    first = server.connections[0]
    server.kill(first)
    await eventually(lambda: len(server.connections) == 2)
    second = server.connections[1]
    await eventually(lambda: sorted(second.listened) == ["a", "b"])  # LISTEN again, for every channel in use
    await bus.publish("a", "after")
    await eventually(lambda: got == ["after"])
    assert bus._pool.released == []  # the pool took the dead connection back by itself
    await bus.close()


async def test_reconnecting_waits_longer_after_each_failure(server, monkeypatch):
    waits = []
    real_sleep = asyncio.sleep

    async def sleep(delay, *args):
        if delay >= 1:
            waits.append(delay)
            delay = 0
        await real_sleep(delay, *args)

    monkeypatch.setattr(postgresbus.asyncio, "sleep", sleep)
    bus = fake_bus(server, max_reconnect_delay=4.0)
    await bus.subscribe("a", print)
    server.down = True
    server.kill(server.connections[0])
    await eventually(lambda: len(waits) >= 5)
    server.down = False
    await eventually(lambda: len(server.connections) == 2)
    assert waits[:5] == [1.0, 2.0, 4.0, 4.0, 4.0]  # doubling, up to the cap
    await bus.close()


async def test_what_is_published_while_the_listener_is_away_is_missed(server):
    bus = fake_bus(server, reconnect_delay=0.05)
    got = []
    await bus.subscribe("a", got.append)
    server.kill(server.connections[0])
    await bus.publish("a", "while away")  # publishing needs no listener
    await eventually(lambda: len(server.connections) == 2)
    await bus.publish("a", "after")
    await eventually(lambda: got == ["after"])
    assert "while away" in [payload for _, payload in server.notified]  # it was sent, and nobody heard it
    await bus.close()


async def test_a_connection_that_stops_answering_is_replaced(server):
    bus = fake_bus(server, reconnect_delay=0.01, ping_interval=0.02, ping_timeout=0.02)
    got = []
    await bus.subscribe("a", got.append)
    server.connections[0].hangs = True  # open as far as anyone can tell, but silent
    await eventually(lambda: len(server.connections) == 2)
    await eventually(lambda: server.connections[1].listened == ["a"])
    await bus.publish("a", "back")
    await eventually(lambda: got == ["back"])
    await bus.close()


async def test_a_subscribe_while_the_connection_is_down_fails_and_leaves_nothing(server):
    bus = fake_bus(server)
    server.down = True
    with pytest.raises(ConnectionError):
        await bus.subscribe("a", print)
    assert bus._callbacks == {} and bus._conn is None and bus._supervisor is None
    server.down = False
    got = []
    await bus.subscribe("a", got.append)  # the next attempt connects
    await bus.publish("a", "ok")
    await eventually(lambda: got == ["ok"])
    await bus.close()


async def test_a_cancelled_subscribe_leaves_nothing_behind(server):
    bus = fake_bus(server)
    gate = asyncio.Event()
    acquire = bus._pool.acquire

    async def slow(timeout=None):
        await gate.wait()
        return await acquire(timeout)

    bus._pool.acquire = slow
    task = asyncio.get_running_loop().create_task(bus.subscribe("a", print))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert bus._callbacks == {}
    await bus.close()


async def test_the_listener_is_let_go_when_it_is_lost_and_nobody_listens_any_more(server):
    bus = fake_bus(server, reconnect_delay=0.01)
    off = await bus.subscribe("a", print)
    await off()
    server.kill(server.connections[0])
    await eventually(bus._supervisor.done)
    assert bus._conn is None and len(server.connections) == 1  # no reconnecting for nothing
    got = []
    await bus.subscribe("a", got.append)  # a later subscribe starts again
    assert len(server.connections) == 2
    await bus.close()


# -- closing and construction ------------------------------------------------------------------


async def test_close_gives_back_the_connection_and_closes_only_a_pool_it_made(server, monkeypatch):
    theirs = FakePool(server)
    bus = PostgresBus(pool=theirs)
    await bus.subscribe("a", print)
    conn = server.connections[0]
    supervisor = bus._supervisor
    await bus.close()
    await bus.close()  # twice is harmless
    assert theirs.released == [conn] and not theirs.closed and not conn.closed
    assert supervisor.done()

    made = FakePool(server)

    async def create_pool(dsn, **options):
        made.dsn = dsn
        return made

    monkeypatch.setattr("asyncpg.create_pool", create_pool)
    own = PostgresBus("postgresql+asyncpg://u:p@h/db")
    await own.subscribe("a", print)
    await own.close()
    assert made.closed and made.dsn == "postgresql://u:p@h/db"  # SQLAlchemy's "+asyncpg" is dropped


async def test_a_closed_bus_refuses_to_publish_or_subscribe(server):
    bus = fake_bus(server)
    await bus.close()
    with pytest.raises(RuntimeError, match="closed"):
        await bus.publish("a", "x")
    with pytest.raises(RuntimeError, match="closed"):
        await bus.subscribe("a", print)
    assert server.connections == []


def test_a_bus_needs_a_dsn_or_a_pool_and_not_both():
    with pytest.raises(ValueError, match="exactly one"):
        PostgresBus()
    with pytest.raises(ValueError, match="exactly one"):
        PostgresBus("postgresql://x", pool=object())


def test_without_asyncpg_the_error_names_the_install_command(monkeypatch):
    monkeypatch.setitem(sys.modules, "asyncpg", None)
    with pytest.raises(ImportError, match=r'pip install "rational\[postgres\]"'):
        PostgresBus("postgresql://x")


# -- in an app ---------------------------------------------------------------------------------


async def test_session_change_on_one_worker_updates_a_page_on_another(server):
    driver = MemorySessionDriver()
    a, b = worker(driver, fake_bus(server)), worker(driver, fake_bus(server))
    one = Raw(a)
    m1, html1 = await one.open_page()
    two = Raw(b)
    two.cookie = one.cookie
    m2, _html2 = await two.open_page()
    stream = two.stream(m2)
    assert await stream.next() == {"hello": 0}
    await eventually(lambda: any(c.listeners for c in server.connections))  # worker B is subscribed

    status, data = await one.event(m1, handler_of(html1))
    assert status == 200 and "Items: 1" in json.dumps(data["patches"])
    await stream.until("Items: 1", timeout=3)
    await stream.close()
    await a.bus.close()
    await b.bus.close()


@pytest.mark.skipif(not REAL, reason="needs RATIONAL_TEST_POSTGRES")
async def test_a_real_server_ending_the_listening_session_is_survived():
    import asyncpg

    bus = PostgresBus(REAL)
    bus.reconnect_delay = 0.05
    channel, got = channel_name(), []
    await bus.subscribe(channel, got.append)
    pid = bus._conn.get_server_pid()
    admin = await asyncpg.connect(REAL.replace("+asyncpg", ""))
    assert await admin.fetchval("SELECT pg_terminate_backend($1)", pid)
    await admin.close()
    old = bus._conn
    await eventually(lambda: bus._conn is not old and bus._conn is not None and not bus._conn.is_closed(), timeout=10)
    await bus.publish(channel, "after")  # LISTEN was issued again on the new connection
    await eventually(lambda: got == ["after"])
    await bus.close()


@pytest.mark.skipif(not REAL, reason="needs RATIONAL_TEST_POSTGRES")
async def test_a_given_pool_stays_open_and_is_whole_after_close():
    import asyncpg

    pool = await asyncpg.create_pool(REAL.replace("+asyncpg", ""), min_size=1, max_size=3)
    bus = PostgresBus(pool=pool)
    channel, got = channel_name(), []
    await bus.subscribe(channel, got.append)
    await bus.publish(channel, "x")
    await eventually(lambda: got == ["x"])
    await bus.close()
    assert await pool.fetchval("SELECT 1") == 1  # the pool is still usable
    # the connection went back with its LISTEN undone: nothing is listening on it
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM pg_listening_channels()") == 0
    await pool.close()
