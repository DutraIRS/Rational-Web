"""When the app stops, it lets go of the connections its stores hold, and only of those."""

import pytest
from starlette.testclient import TestClient

from rational import App, PersistentSessionStore
from rational.bots import Limiter
from rational.jobs import Jobs, RedisJobStore
from rational.stores import MemorySessionDriver, RedisSessionDriver, SQLSessionDriver, claim_once


class Recording(MemorySessionDriver):
    def __init__(self, closed: list[str], name: str) -> None:
        super().__init__()
        self.closed, self.name = closed, name

    async def close(self) -> None:
        self.closed.append(self.name)


def test_the_app_closes_its_stores_when_it_stops():
    closed: list[str] = []
    app = App(
        session_store=PersistentSessionStore(Recording(closed, "sessions")),
        page_snapshots=Recording(closed, "snapshots"),
    )
    app.limiter = Limiter(Recording(closed, "limits"))
    with TestClient(app.fastapi):
        assert closed == []
    assert sorted(closed) == ["limits", "sessions", "snapshots"]


def test_a_store_that_fails_to_close_does_not_keep_the_others_open():
    closed: list[str] = []

    class Failing(MemorySessionDriver):
        async def close(self) -> None:
            raise ConnectionError("gone")

    app = App(session_store=PersistentSessionStore(Failing()), page_snapshots=Recording(closed, "snapshots"))
    with TestClient(app.fastapi):
        pass
    assert closed == ["snapshots"]


class Client:
    closed = False

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.parametrize("store", [RedisSessionDriver, RedisJobStore])
async def test_redis_stores_close_only_a_client_they_made(monkeypatch, store):
    client = Client()
    monkeypatch.setattr("redis.asyncio.Redis.from_url", lambda url, **options: client)
    made = store(url="redis://x")
    await made.close()
    await made.close()  # twice is harmless
    assert client.closed

    theirs = Client()
    await store(theirs).close()
    assert not theirs.closed


def test_a_redis_store_without_a_client_or_url_says_what_it_needs():
    with pytest.raises(ValueError, match="RedisSessionDriver needs a redis client or url="):
        RedisSessionDriver()


async def test_the_sql_store_closes_only_a_database_it_made(tmp_path, monkeypatch):
    from rational.backend.database import Database

    disposed: list[Database] = []
    original = Database.dispose

    async def dispose(self: Database) -> None:
        disposed.append(self)
        await original(self)

    monkeypatch.setattr(Database, "dispose", dispose)
    made = SQLSessionDriver(f"sqlite+aiosqlite:///{tmp_path / 'a.db'}")
    await made.set("k", b"v", 60)
    await made.close()
    await made.close()  # twice is harmless
    assert disposed == [made.db]

    theirs = Database(f"sqlite+aiosqlite:///{tmp_path / 'b.db'}")
    shared = SQLSessionDriver(theirs)
    await shared.set("k", b"v", 60)
    await shared.close()
    assert disposed == [made.db]  # the app's own database stays open
    await theirs.dispose()


async def test_jobs_close_their_store_when_the_app_stops():
    closed: list[str] = []

    class Store(RedisJobStore):
        async def close(self) -> None:
            closed.append("jobs")

    app = App()
    Jobs(app, store=Store(Client()))
    with TestClient(app.fastapi):
        pass
    assert closed == ["jobs"]


async def test_a_claim_is_granted_once_until_it_expires(monkeypatch):
    store = MemorySessionDriver()
    assert await claim_once(store, "k", 0.2)
    assert not await claim_once(store, "k", 0.2)
    now = __import__("time").monotonic()
    monkeypatch.setattr("time.monotonic", lambda: now + 5)  # past the one-second minimum
    assert await claim_once(store, "k", 0.2)
