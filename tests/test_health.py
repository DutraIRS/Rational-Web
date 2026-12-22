"""Health checks: liveness, readiness, what they check, and what they never say."""

import asyncio
import logging
import threading
import time

import fakeredis
import pytest

from rational import App, MemoryBus, PersistentSessionStore, RedisBus
from rational.backend.database import Database
from rational.health import LIVE_PATH, READY_PATH
from rational.stores import MemorySessionDriver
from rational.testing import TestClient


def make_app(**options):
    app = App(**options)
    app.health.cache_seconds = 0  # each request checks again
    return app


def ready(app):
    return TestClient(app).http.get(READY_PATH)


def test_liveness_answers_without_a_session_or_cookie():
    app = make_app()
    response = TestClient(app).http.get(LIVE_PATH)

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert "set-cookie" not in response.headers
    assert response.headers["cache-control"] == "no-store"
    assert len(app.sessions._new) == 0 and len(app.sessions._store) == 0


def test_readiness_passes_for_a_plain_app_and_creates_no_session():
    app = make_app()
    response = ready(app)

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"session_store": "ok"}}
    assert "set-cookie" not in response.headers
    assert len(app.sessions._new) == 0 and len(app.sessions._store) == 0


def test_probes_also_answer_head_and_api_only_apps():
    app = make_app(api_only=True)
    client = TestClient(app).http

    assert client.head(LIVE_PATH).status_code == 200
    assert client.head(READY_PATH).status_code == 200
    assert client.get(READY_PATH).status_code == 200


def test_a_failing_check_answers_503_and_names_it_but_not_why(caplog):
    app = make_app()
    caplog.set_level(logging.WARNING, logger="rational")

    @app.health.check
    async def search_index():
        raise RuntimeError("connect to postgres://admin:hunter2@10.0.0.5/shop failed")

    @app.health.check(name="queue")
    def queue_depth():
        return True

    response = ready(app)

    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "checks": {"session_store": "ok", "search_index": "failed", "queue": "ok"},
    }
    assert "hunter2" not in response.text and "postgres" not in response.text and "RuntimeError" not in response.text
    logged = "\n".join(f"{r.getMessage()} {r.exc_text or ''}" for r in caplog.records)
    assert "search_index" in logged
    assert any(r.exc_info and "hunter2" in str(r.exc_info[1]) for r in caplog.records)  # the detail is logged


def test_a_check_that_returns_false_fails_and_a_plain_function_may_block():
    app = make_app()

    @app.health.check
    def disk_has_room():
        time.sleep(0.01)
        return False

    assert ready(app).json()["checks"]["disk_has_room"] == "failed"


def test_a_hung_check_times_out_instead_of_hanging_the_probe(caplog):
    app = make_app()
    caplog.set_level(logging.WARNING, logger="rational")

    @app.health.check(timeout=0.05)
    async def stuck():
        await asyncio.sleep(30)

    started = time.perf_counter()
    response = ready(app)

    assert time.perf_counter() - started < 5
    assert response.status_code == 503
    assert response.json()["checks"]["stuck"] == "failed"
    assert any("did not answer" in r.getMessage() for r in caplog.records)


def test_the_app_wide_timeout_applies_to_checks_without_their_own():
    app = make_app()
    app.health.timeout = 0.05

    @app.health.check
    async def slow():
        await asyncio.sleep(30)

    assert ready(app).json()["checks"]["slow"] == "failed"


def test_a_check_may_not_reuse_a_name():
    app = make_app()

    @app.health.check
    async def one(): ...

    with pytest.raises(ValueError, match="already exists"):
        app.health.check(name="one")(lambda: None)
    with pytest.raises(ValueError, match="already exists"):
        app.health.check(name="session_store")(lambda: None)
    with pytest.raises(ValueError, match="positive"):
        app.health.check(timeout=0)(lambda: None)


def test_a_failure_is_logged_in_full_once_and_recovery_is_logged(caplog):
    app = make_app()
    caplog.set_level(logging.DEBUG, logger="rational")
    healthy = False

    @app.health.check
    async def flaky():
        if not healthy:
            raise RuntimeError("down")

    ready(app)
    ready(app)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "flaky" in r.getMessage()]
    assert len(warnings) == 1  # the second failure is quiet: probes come every few seconds
    healthy = True
    assert ready(app).status_code == 200
    assert any(r.levelno == logging.INFO and "passes again" in r.getMessage() for r in caplog.records)


def test_the_answer_is_kept_for_a_moment_so_callers_cannot_hammer_the_dependencies():
    app = App()
    app.health.cache_seconds = 60
    calls = []

    @app.health.check
    async def counted():
        calls.append(1)

    client = TestClient(app).http
    for _ in range(5):
        assert client.get(READY_PATH).status_code == 200
    assert len(calls) == 1


async def test_callers_that_arrive_together_share_one_run():
    app = App()
    calls = []

    @app.health.check
    async def counted():
        calls.append(1)
        await asyncio.sleep(0.05)

    results = await asyncio.gather(*(app.health.run() for _ in range(10)))
    assert len(calls) == 1
    assert all(r == results[0] for r in results)


def test_it_answers_503_while_the_server_stops():
    app = make_app()
    app.end_streams()

    response = ready(app)

    assert response.status_code == 503
    assert response.json()["status"] == "stopping"
    assert TestClient(app).http.get(LIVE_PATH).status_code == 200  # the process still lives


def test_the_database_is_checked_and_its_address_stays_private(tmp_path):
    good = make_app(database=f"sqlite+aiosqlite:///{tmp_path / 'ok.db'}")
    assert ready(good).json()["checks"]["database"] == "ok"

    secret_url = "sqlite+aiosqlite:///" + str(tmp_path / "missing-folder" / "secret-name.db")
    bad = make_app(database=secret_url)
    response = ready(bad)

    assert response.status_code == 503
    assert response.json()["checks"]["database"] == "failed"
    assert "secret-name" not in response.text and "missing-folder" not in response.text


class Broken(MemorySessionDriver):  # a subclass: not the plain in-memory driver
    async def get(self, key):
        raise ConnectionError("redis://:topsecret@cache.internal:6379 refused")


def test_a_persistent_session_store_is_reached_through_its_driver():
    assert ready(make_app(session_store=PersistentSessionStore(MemorySessionDriver()))).status_code == 200

    response = ready(make_app(session_store=PersistentSessionStore(Broken())))

    assert response.status_code == 503
    assert response.json()["checks"]["session_store"] == "failed"
    assert "topsecret" not in response.text


def test_the_rate_limiter_and_page_snapshot_stores_are_checked_when_they_are_not_in_memory():
    app = make_app()
    assert "rate_limiter" not in ready(app).json()["checks"]
    assert "page_snapshots" not in ready(app).json()["checks"]

    from rational.bots import Limiter

    app = make_app(page_snapshots=Broken())
    app.limiter = Limiter(Broken())
    checks = ready(app).json()["checks"]

    assert checks["rate_limiter"] == checks["page_snapshots"] == "failed"


def test_the_bus_is_checked():
    assert ready(make_app(bus=MemoryBus())).json()["checks"]["bus"] == "ok"

    redis = fakeredis.FakeAsyncRedis()
    assert ready(make_app(bus=RedisBus(redis))).json()["checks"]["bus"] == "ok"

    class Gone:
        async def ping(self):
            raise ConnectionError("no route to 10.1.2.3")

    bus = RedisBus(redis)
    bus.client = Gone()
    response = ready(make_app(bus=bus))
    assert response.status_code == 503
    assert response.json()["checks"]["bus"] == "failed"
    assert "10.1.2.3" not in response.text


def test_a_custom_backend_may_offer_ping():
    class Backend(MemorySessionDriver):
        pinged = 0

        async def ping(self):
            Backend.pinged += 1

    ready(make_app(session_store=PersistentSessionStore(Backend())))
    assert Backend.pinged == 1


async def test_the_database_check_leaves_no_connection_open(tmp_path):
    db = Database(f"sqlite+aiosqlite:///{tmp_path / 'x.db'}")
    app = App(database=db)
    app.health.cache_seconds = 0
    assert (await app.health.run())["database"] is True
    await db.dispose()


async def test_a_plain_check_that_hangs_takes_one_thread_however_often_it_is_probed():
    app = make_app()
    app.health.timeout = 0.02
    release, calls = threading.Event(), []

    @app.health.check
    def warehouse():
        calls.append(1)
        release.wait(10)

    try:
        for _ in range(5):
            assert (await app.health.run())["warehouse"] is False
        assert len(calls) == 1
    finally:
        release.set()
    async with asyncio.timeout(5):
        while not (await app.health.run())["warehouse"]:  # it answers again: so does the check
            await asyncio.sleep(0.01)
