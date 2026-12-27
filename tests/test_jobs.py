"""Background jobs: queueing, validation, retries, leases, schedules, and all three stores."""

import asyncio
import inspect
import os
import threading
import time
import types
import uuid

import fakeredis
import pytest
from pydantic import BaseModel

from rational import App
from rational.jobs import Jobs, MemoryJobStore, RedisJobStore, SQLJobStore
from rational.testing import TestClient

STORES = ["memory", "redis", "sql"] + (["real-redis"] if os.environ.get("RATIONAL_TEST_REDIS") else [])


@pytest.fixture(params=STORES)
async def store(request):
    if request.param == "memory":
        store: MemoryJobStore | RedisJobStore | SQLJobStore = MemoryJobStore()
    elif request.param == "real-redis":  # a fresh prefix, so tests sharing the server never meet
        store = RedisJobStore(url=os.environ["RATIONAL_TEST_REDIS"], prefix=f"test:{uuid.uuid4().hex}")
    elif request.param == "sql":
        tmp_path = request.getfixturevalue("tmp_path")
        store = SQLJobStore(f"sqlite+aiosqlite:///{(tmp_path / 'jobs.db').as_posix()}")
    else:
        store = RedisJobStore(fakeredis.FakeAsyncRedis())
    yield store
    await store.close()  # in the test's own loop, as an app does; the SQL store holds a file the cleanup deletes


class Order(BaseModel):
    id: int
    total: float


async def test_jobs_run_with_validated_arguments(store):
    jobs = Jobs(store=store)
    seen = []

    @jobs.job()
    async def receipt(order: Order, copies: int = 1) -> None:
        seen.append((order, copies))

    @jobs.job()
    def blocking(text: str) -> None:  # plain functions run in a worker thread
        seen.append(text)

    await receipt.enqueue(Order(id=1, total=9.5), copies=2)
    await blocking.enqueue("hi")
    assert await jobs.run_pending() == 2
    assert len(seen) == 2 and "hi" in seen  # jobs run in any order
    assert (Order(id=1, total=9.5), 2) in seen  # the model came back from JSON as a model
    await receipt(Order(id=2, total=1), copies=3)  # calling the job runs it now
    assert seen[-1][1] == 3


async def test_bad_arguments_fail_when_queued():
    jobs = Jobs()

    @jobs.job()
    async def greet(name: str) -> None: ...

    with pytest.raises(TypeError):
        await greet.enqueue()  # type: ignore[call-arg]
    with pytest.raises(TypeError, match="JSON-compatible"):
        await greet.enqueue(object())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="already registered"):
        jobs.job(name=greet.name)(lambda: None)


async def test_failures_are_retried_then_dropped(store, caplog):
    jobs = Jobs(store=store)
    calls = []

    @jobs.job(retries=2, backoff=0)  # backoff 0: retries are due at once
    async def flaky() -> None:
        calls.append(1)
        raise RuntimeError("boom")

    @jobs.job(timeout=0.01, retries=0)
    async def slow() -> None:
        await asyncio.sleep(1)

    await flaky.enqueue()
    await slow.enqueue()
    await jobs.run_pending()
    assert len(calls) == 3  # the first run and two retries
    assert "failed after 3 attempts" in caplog.text and "failed after 1 attempts" in caplog.text
    assert await jobs.run_pending() == 0


async def test_a_job_cut_off_runs_again_after_its_lease(store):
    await store.push(b'{"id":"1"}', 0)
    assert await store.claim(now=10, lease=30) == b'{"id":"1"}'
    assert await store.claim(now=20, lease=30) is None  # still leased
    assert await store.claim(now=41, lease=30) == b'{"id":"1"}'  # lease ran out: handed out again
    await store.release(b'{"id":"1"}')
    assert await store.claim(now=100, lease=30) is None


async def test_once_is_first_come_across_workers(store):
    assert await store.once("tick:1", 60)
    assert not await store.once("tick:1", 60)
    assert await store.once("tick:2", 60)


async def test_unknown_jobs_are_dropped(caplog):
    store = MemoryJobStore()
    await store.push(b'{"id":"x","job":"gone","args":[],"kwargs":{},"attempt":0}', 0)
    assert await Jobs(store=store).run_pending() == 1
    assert "not registered" in caplog.text and not store.queued and not store.leased


async def test_workers_run_jobs_while_the_app_runs():
    app = App()
    jobs = Jobs(app, concurrency=2, poll=5)
    done = asyncio.Event()

    @jobs.job()
    async def ping() -> None:
        done.set()

    async with app.fastapi.router.lifespan_context(app.fastapi):
        await ping.enqueue()
        await asyncio.wait_for(done.wait(), 2)  # woken at once, not after the 5 s poll
    assert not jobs._workers


async def test_schedules_run_once_per_interval_across_workers():
    store = MemoryJobStore()
    runs = []
    workers = [Jobs(store=store, poll=0.01) for _ in range(2)]
    for jobs in workers:

        @jobs.every(seconds=0.2)
        async def tick() -> None:
            runs.append(time.time())

    started = time.time()
    for jobs in workers:
        await jobs.start()
    deadline = time.monotonic() + 5  # a slow machine may take a while to run the first ones
    while len(runs) < 3 and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    for jobs in workers:
        await jobs.stop()
    slots = int(time.time() // 0.2) - int(started // 0.2)  # intervals that began during the test
    assert 1 <= len(runs) <= slots  # at most one run per interval, not one per worker

    with pytest.raises(ValueError, match="positive interval"):
        Jobs().every()


async def test_a_schedule_never_runs_before_its_interval_starts(monkeypatch):
    clock = [100.05]
    sleep = asyncio.sleep
    early = [0.015]

    async def wakes_early(seconds):  # a Windows timer can wake up to a tick (about 16 ms) early: once, here
        clock[0] += seconds - early.pop() if early else seconds
        await sleep(0)

    jobs = Jobs()

    @jobs.every(seconds=1)
    async def tick() -> None: ...

    job, every = jobs._schedules[0]
    ran_at = []

    async def enqueue(*args, **kwargs):
        ran_at.append(clock[0])
        raise asyncio.CancelledError  # one run is enough

    monkeypatch.setattr(job, "enqueue", enqueue)
    monkeypatch.setattr("rational.jobs.time", types.SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr("rational.jobs.asyncio.sleep", wakes_early)
    with pytest.raises(asyncio.CancelledError):
        await jobs._tick(job, every)
    assert ran_at[0] >= 101.0 - 1e-9  # at the start of its interval, not 15 ms before


def test_jobs_settings_are_checked():
    with pytest.raises(ValueError, match="concurrency"):
        Jobs(concurrency=0)
    with pytest.raises(ValueError, match="redis client or url"):
        RedisJobStore()


async def test_schedules_wait_for_their_interval_and_do_not_run_at_startup():
    jobs = Jobs(poll=0.01)
    runs = []

    @jobs.every(hours=1)
    async def hourly() -> None:
        runs.append(True)

    await jobs.start()
    await asyncio.sleep(0.05)
    started = time.monotonic()
    await jobs.stop()
    assert runs == [] and time.monotonic() - started < 1  # and a sleeping schedule does not delay stopping


async def test_workers_and_schedules_survive_a_store_outage(caplog):
    class Flaky(MemoryJobStore):
        down = True

        async def claim(self, now, lease):
            if self.down:
                raise ConnectionError("the store is down")
            return await super().claim(now, lease)

        async def once(self, key, ttl):
            if self.down:
                raise ConnectionError("the store is down")
            return await super().once(key, ttl)

    store = Flaky()
    jobs = Jobs(store=store, poll=0.001)
    done = asyncio.Event()
    ticks = asyncio.Event()

    @jobs.job()
    async def work() -> None:
        done.set()

    @jobs.every(seconds=0.02)
    async def tick() -> None:
        ticks.set()

    await work.enqueue()
    await jobs.start()
    await asyncio.sleep(0.05)  # every attempt so far failed
    assert not done.is_set() and not ticks.is_set()
    assert caplog.text.count("could not run jobs") == 1  # many attempts, one report
    store.down = False
    async with asyncio.timeout(3):
        await done.wait()
        await ticks.wait()
    await jobs.stop()


async def test_unreadable_records_are_dropped(caplog):
    store = MemoryJobStore()
    for record in (b"not json", b"[1, 2]", b'{"job": "x"}'):
        await store.push(record, 0.0)
    jobs = Jobs(store=store)
    assert await jobs.run_pending() == 3
    assert "unreadable" in caplog.text and not store.queued and not store.leased


async def test_jobs_run_in_the_order_they_are_due():
    store = MemoryJobStore()
    for record, due in ((b"late", 3.0), (b"first", 1.0), (b"second", 2.0), (b"future", 9.0)):
        await store.push(record, due)
    assert [await store.claim(5.0, 60.0) for _ in range(4)] == [b"first", b"second", b"late", None]


async def test_enqueue_in_is_a_coroutine_like_enqueue():
    jobs = Jobs()

    @jobs.job()
    async def later(n: int) -> None: ...

    assert inspect.iscoroutinefunction(later.enqueue_in)
    assert isinstance(await later.enqueue_in(60, 1), str)
    assert await jobs.run_pending() == 0


async def test_once_is_granted_again_after_its_time(monkeypatch):
    store = MemoryJobStore()
    assert await store.once("a", 60)
    assert not await store.once("a", 60)
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now + 61)
    assert await store.once("a", 60)


async def test_the_sql_store_runs_queued_jobs_end_to_end(tmp_path):
    store = SQLJobStore(f"sqlite+aiosqlite:///{(tmp_path / 'jobs.db').as_posix()}")
    jobs = Jobs(store=store)
    seen = []

    @jobs.job()
    async def crawl(url: str) -> None:
        seen.append(url)

    await crawl.enqueue("https://x.example/a")
    await crawl.enqueue_in(-1, "https://x.example/b")  # due at once
    assert await jobs.run_pending() == 2
    assert sorted(seen) == ["https://x.example/a", "https://x.example/b"]
    assert await jobs.run_pending() == 0
    await store.close()


async def test_a_running_job_keeps_its_lease_and_a_finished_one_does_not_get_it_back(store):
    await store.push(b'{"id":"1"}', due=0)
    assert await store.claim(now=10, lease=30) == b'{"id":"1"}'
    await store.renew(b'{"id":"1"}', until=70)
    assert await store.claim(now=60, lease=30) is None  # its first lease ran out at 40
    await store.release(b'{"id":"1"}')
    await store.renew(b'{"id":"1"}', until=200)
    assert await store.claim(now=300, lease=30) is None


async def test_a_job_that_takes_longer_than_its_lease_runs_once(store):
    jobs = Jobs(store=store, lease=2.4, poll=0.02, concurrency=3)  # long enough for a slow machine to renew it
    started = []

    @jobs.job()
    async def charge(order: int) -> None:
        started.append(order)
        await asyncio.sleep(3)

    await charge.enqueue(1)
    await jobs.start()
    await asyncio.sleep(3.2)
    await jobs.stop(1)
    assert started == [1]


async def test_a_store_that_cannot_renew_leases_still_works_and_one_that_fails_to_is_logged(caplog):
    class Plain(MemoryJobStore):
        renew = None

    class Flaky(MemoryJobStore):
        async def renew(self, record, until):
            raise ConnectionError("store away")

    for store in (Plain(), Flaky()):
        jobs = Jobs(store=store, lease=0.05)
        done = []

        @jobs.job()
        async def work() -> None:
            await asyncio.sleep(0.1)
            done.append(1)  # noqa: B023 - called within this turn of the loop

        await work.enqueue()
        assert await jobs.run_pending() == 1 and done == [1]
    assert "could not renew the lease" in caplog.text


def test_a_second_test_client_leaves_the_workers_to_the_first():
    app, done = App(), threading.Event()
    jobs = Jobs(app)

    @jobs.job()
    async def work() -> None:
        done.set()

    with TestClient(app) as first:
        with TestClient(app):  # its own event loop: stopping the first one's workers from there never ended
            pass
        first.http.portal.call(work.enqueue)
        assert done.wait(5)
    assert jobs._workers == []
