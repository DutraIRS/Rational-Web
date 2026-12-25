"""Background jobs and scheduled tasks.

::

    jobs = Jobs(app)                          # in memory; store=RedisJobStore(url=...) for several workers

    @jobs.job(retries=5)
    async def send_receipt(order_id: int) -> None: ...

    await send_receipt.enqueue(42)            # returns at once; a worker runs it, retrying with backoff
    await send_receipt.enqueue_in(60, 42)     # in a minute

    @jobs.every(hours=1)
    async def clean_up() -> None: ...         # at the start of every hour, on one worker

Arguments are stored as JSON and validated against the function's annotations when the job runs.
Delivery is *at least once*: a job cut off mid-run (a crash, a deploy) runs again once its lease
expires, so write jobs that can safely run twice. A job that is still running keeps its lease, however
long it takes. The memory store loses queued jobs when the process stops; a persistent store keeps them.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import heapq
import inspect
import itertools
import json
import logging
import secrets
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Generic, ParamSpec, Protocol, TypeVar

import anyio.to_thread
from pydantic import validate_call
from pydantic_core import to_jsonable_python

from .concurrency import cancel_and_wait
from .redisclient import RedisBacked
from .stores import MemorySessionDriver, RedisSessionDriver, claim_once
from .stores import SQLJobStore as SQLJobStore  # re-exported: the SQL store of Jobs, next to the other two

if TYPE_CHECKING:
    from .app import App

log = logging.getLogger("rational.jobs")

P = ParamSpec("P")
R = TypeVar("R")


class JobStore(Protocol):
    """Where queued jobs wait. ``claim`` hands a due job to one worker for ``lease`` seconds.

    A store may also have ``async def renew(self, record: bytes, until: float) -> None``, which makes the
    lease of a claimed record last until then. With it, a job may run for longer than its lease; without
    it, another worker takes such a job for lost and starts it a second time.
    """

    async def push(self, record: bytes, due: float) -> None:
        """Queue ``record`` to become due at time ``due``."""
        ...

    async def claim(self, now: float, lease: float) -> bytes | None:
        """A due record, leased to the caller for ``lease`` seconds, or ``None`` if none is due."""
        ...

    async def release(self, record: bytes, retry: bytes | None = None, due: float = 0.0) -> None:
        """Finish a claimed job; with ``retry``, queue that record for ``due`` in the same step."""
        ...

    async def once(self, key: str, ttl: float) -> bool:
        """True for the first caller of ``key`` within ``ttl`` seconds, across every worker."""
        ...

    async def close(self) -> None:
        """Let go of connections: the app is stopping. It may be called more than once."""
        ...


class MemoryJobStore:
    """Jobs in this process's memory: for development, tests and single-worker apps."""

    def __init__(self) -> None:
        self.queued: list[tuple[float, int, bytes]] = []  # a heap: the job due first comes first
        self.leased: dict[bytes, float] = {}
        self._claims = MemorySessionDriver()
        self._order = itertools.count()

    async def push(self, record: bytes, due: float) -> None:
        """Queue ``record`` to become due at time ``due``."""
        heapq.heappush(self.queued, (due, next(self._order), record))

    async def claim(self, now: float, lease: float) -> bytes | None:
        """Lease the job due first for ``lease`` seconds; ``None`` if none is due. Expired leases are queued again."""
        for record, until in list(self.leased.items()):  # leases that ran out: queue again
            if until <= now:
                del self.leased[record]
                await self.push(record, now)
        if not self.queued or self.queued[0][0] > now:
            return None
        record = heapq.heappop(self.queued)[2]
        self.leased[record] = now + lease
        return record

    async def release(self, record: bytes, retry: bytes | None = None, due: float = 0.0) -> None:
        """Finish a leased job. With ``retry``, queue that record to become due at ``due``."""
        self.leased.pop(record, None)
        if retry is not None:
            await self.push(retry, due)

    async def renew(self, record: bytes, until: float) -> None:
        """Make the lease of a claimed job last until ``until``."""
        if record in self.leased:
            self.leased[record] = until

    async def once(self, key: str, ttl: float) -> bool:
        """True for the first caller of ``key`` within ``ttl`` seconds."""
        return await claim_once(self._claims, key, ttl)

    async def close(self) -> None:
        """Nothing to release: the jobs live in this process."""


_CLAIM = """
for _, record in ipairs(redis.call('ZRANGEBYSCORE', KEYS[2], '-inf', ARGV[1])) do
  redis.call('ZREM', KEYS[2], record)
  redis.call('ZADD', KEYS[1], ARGV[1], record)
end
local due = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1], 'LIMIT', 0, 1)
if #due == 0 then return false end
redis.call('ZREM', KEYS[1], due[1])
redis.call('ZADD', KEYS[2], tonumber(ARGV[1]) + tonumber(ARGV[2]), due[1])
return due[1]
"""

_RELEASE = """
redis.call('ZREM', KEYS[2], ARGV[1])
if ARGV[2] ~= '' then redis.call('ZADD', KEYS[1], ARGV[3], ARGV[2]) end
return 1
"""


class RedisJobStore(RedisBacked):
    """Jobs in Redis (``pip install "rational[redis]"``): shared by every worker, kept across restarts.

    Pass a URL or a ``redis.asyncio.Redis`` client created without ``decode_responses``.
    """

    def __init__(self, client: Any = None, *, url: str | None = None, prefix: str = "rational:jobs") -> None:
        super().__init__(client, url=url)
        self.keys = (f"{prefix}:queued", f"{prefix}:leased")
        self.prefix = prefix
        self._claims = RedisSessionDriver(self.client)

    async def push(self, record: bytes, due: float) -> None:
        """Queue ``record`` in Redis to become due at time ``due``."""
        await self.client.zadd(self.keys[0], {record: due})

    async def claim(self, now: float, lease: float) -> bytes | None:
        """Lease the job due first for ``lease`` seconds; ``None`` if none is due. Expired leases are queued again."""
        record = await self.client.eval(_CLAIM, 2, *self.keys, now, lease)
        return bytes(record) if record else None

    async def release(self, record: bytes, retry: bytes | None = None, due: float = 0.0) -> None:
        """Finish a leased job. With ``retry``, queue that record to become due at ``due``."""
        await self.client.eval(_RELEASE, 2, *self.keys, record, retry or b"", due)

    async def renew(self, record: bytes, until: float) -> None:
        """Make the lease of a claimed job last until ``until`` (only if it still has one)."""
        await self.client.zadd(self.keys[1], {record: until}, xx=True)

    async def once(self, key: str, ttl: float) -> bool:
        """True for the first caller of ``key`` within ``ttl`` seconds, across every worker."""
        return await claim_once(self._claims, f"{self.prefix}:once:{key}", ttl)


@dataclass(eq=False)
class Job(Generic[P, R]):
    """A function registered with :meth:`Jobs.job`. Calling it runs it now; ``enqueue`` runs it later."""

    fn: Callable[P, R]
    name: str
    jobs: Jobs
    retries: int = 3
    backoff: float = 2.0  # seconds before retry n: backoff ** n
    timeout: float | None = None
    _validated: Callable[..., Any] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._validated = validate_call(self.fn)
        functools.update_wrapper(self, self.fn)

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R:
        """Run the function now, in this process, without queueing it."""
        return self.fn(*args, **kwargs)

    async def enqueue(self, *args: P.args, **kwargs: P.kwargs) -> str:
        """Queue a run with these arguments and return its id."""
        return await self.jobs._push(self, 0.0, args, kwargs)

    async def enqueue_in(self, seconds: float, *args: P.args, **kwargs: P.kwargs) -> str:
        """Queue a run in ``seconds`` seconds and return its id."""
        return await self.jobs._push(self, seconds, args, kwargs)

    async def _run(self, args: list[Any], kwargs: dict[str, Any]) -> None:
        if inspect.iscoroutinefunction(self.fn):
            async with asyncio.timeout(self.timeout):
                await self._validated(*args, **kwargs)
        else:  # a plain function may block: run it in a thread (it cannot be interrupted)
            await anyio.to_thread.run_sync(functools.partial(self._validated, *args, **kwargs))


class Jobs:
    """Runs jobs on ``concurrency`` workers in each process, while the app runs.

    ``Jobs(app)`` starts and stops with the app. Without an app, call :meth:`start` and :meth:`stop`.
    """

    def __init__(
        self,
        app: App | None = None,
        *,
        store: JobStore | None = None,
        concurrency: int = 4,
        poll: float = 1.0,
        lease: float = 300.0,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be at least 1")
        self.store: JobStore = MemoryJobStore() if store is None else store
        self.concurrency = concurrency
        self.poll = poll
        self.lease = lease
        self.registry: dict[str, Job[Any, Any]] = {}
        self._schedules: list[tuple[Job[Any, Any], float]] = []
        self._workers: list[asyncio.Task[None]] = []
        self._ticks: list[asyncio.Task[None]] = []
        self._store_down = False
        self._wake: asyncio.Event | None = None  # made in start(), on the loop that runs the workers
        self._loop: asyncio.AbstractEventLoop | None = None  # that loop
        self._stopping = False
        self.app = app
        if app is not None:
            app.on_startup(self.start)
            app.on_shutdown(self._shut_down)

    def job(
        self, *, name: str | None = None, retries: int = 3, backoff: float = 2.0, timeout: float | None = None
    ) -> Callable[[Callable[P, R]], Job[P, R]]:
        """Register a function (``async def`` or plain) as a job. ``name`` defaults to its qualified name."""

        def decorator(fn: Callable[P, R]) -> Job[P, R]:
            key = name or f"{fn.__module__}.{fn.__qualname__}"
            if key in self.registry:
                raise ValueError(f"a job named {key!r} is already registered")
            job: Job[P, R] = Job(fn, key, self, retries, backoff, timeout)
            self.registry[key] = job
            return job

        return decorator

    def every(
        self, *, seconds: float = 0, minutes: float = 0, hours: float = 0, days: float = 0, retries: int = 3
    ) -> Callable[[Callable[[], R]], Job[[], R]]:
        """Run a function with no arguments once per interval, on one worker of all the app's processes.

        Intervals are counted from the Unix epoch, so ``hours=24`` runs at midnight UTC. Starting the
        app does not run it, and a moment when no worker is up is skipped, as with cron.
        """
        interval = seconds + 60 * minutes + 3600 * hours + 86400 * days
        if interval <= 0:
            raise ValueError("every() needs a positive interval")

        def decorator(fn: Callable[[], R]) -> Job[[], R]:
            job = self.job(retries=retries)(fn)
            self._schedules.append((job, interval))
            return job

        return decorator

    async def _push(self, job: Job[Any, Any], delay: float, args: Any, kwargs: Any) -> str:
        inspect.signature(job.fn).bind(*args, **kwargs)  # wrong arguments fail here, not later on a worker
        job_id = secrets.token_hex(8)
        record = {"id": job_id, "job": job.name, "args": list(args), "kwargs": kwargs, "attempt": 0}
        await self.store.push(_dump(record), time.time() + max(0.0, delay))
        if self._wake is not None:
            self._wake.set()
        return job_id

    async def start(self) -> None:
        """Start the workers and schedules of this process."""
        if self._workers:
            return
        self._stopping = False
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self._workers = [asyncio.create_task(self._work()) for _ in range(self.concurrency)]
        self._ticks = [asyncio.create_task(self._tick(job, every)) for job, every in self._schedules]

    async def stop(self, grace: float = 10.0) -> None:
        """Stop taking jobs, let running ones finish for up to ``grace`` seconds, then cancel them."""
        self._stopping = True
        if self._wake is not None:
            self._wake.set()
        ticks, self._ticks = self._ticks, []
        await cancel_and_wait(ticks)
        workers, self._workers = self._workers, []
        if workers:
            _, pending = await asyncio.wait(workers, timeout=grace)
            await cancel_and_wait(pending)

    async def _shut_down(self) -> None:
        if self._loop not in (None, asyncio.get_running_loop()):
            return  # a second test client of the app: the workers run for the first one, which stops them
        await self.stop()
        await self.store.close()

    async def run_pending(self) -> int:
        """Run every job that is due now, in this task, and return how many ran (for tests and scripts)."""
        count = 0
        while (record := await self.store.claim(time.time(), self.lease)) is not None:
            await self._handle(record)
            count += 1
        return count

    async def _work(self) -> None:
        while not self._stopping:
            try:
                record = await self.store.claim(time.time(), self.lease)
                if self._store_down:
                    self._store_down = False
                    log.warning("the job store is back")
                if record is not None:
                    await self._handle(record)
                    continue
            except Exception:  # the store is down, say: a job left unfinished runs again when its lease ends
                if not self._store_down:  # once per outage: workers retry many times a minute
                    self._store_down = True
                    log.exception("could not run jobs; trying again until it works")
            if self._wake is None:
                raise RuntimeError("the job worker was not started")
            self._wake.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), self.poll)

    async def _tick(self, job: Job[Any, Any], every: float) -> None:
        while True:
            slot = int(time.time() // every) + 1
            # A timer may wake early (on Windows, by up to 16 ms): sleep again until the interval has started.
            while (wait := slot * every - time.time()) > 0:  # noqa: ASYNC110 - a time on the clock, not an event
                await asyncio.sleep(wait)
            try:
                if await self.store.once(f"{job.name}:{slot}", every):
                    await job.enqueue()
            except Exception:
                log.exception("could not schedule job %s; trying again next time", job.name)

    async def _handle(self, record: bytes) -> None:
        try:
            data = json.loads(record)
            job, args, kwargs = self.registry.get(data["job"]), data["args"], data["kwargs"]
            attempt = data["attempt"] + 1
        except (ValueError, KeyError, TypeError):
            log.error("dropped an unreadable job: %r", record[:200])  # noqa: TRY400 - the record says it all
            await self.store.release(record)
            return
        if job is None:
            log.error("job %s (%s) is not registered in this process; dropped", data["job"], data.get("id"))
            await self.store.release(record)
            return
        try:
            async with self._keeping_lease(record):
                await job._run(args, kwargs)
        except asyncio.CancelledError:
            raise  # stopping: the lease runs out and another worker takes the job
        except Exception as exc:  # noqa: BLE001 - reported, and retried until the last attempt
            final = attempt > job.retries
            self._count(job, "failed" if final else "retried")
            await self._report(exc, data, job, attempt, final)
            if final:
                await self.store.release(record)
                return
            retry = _dump({**data, "attempt": attempt})
            await self.store.release(record, retry, time.time() + job.backoff**attempt)
            return
        self._count(job, "succeeded")
        await self.store.release(record)

    @contextlib.asynccontextmanager
    async def _keeping_lease(self, record: bytes) -> AsyncIterator[None]:
        """Renew the lease of a job for as long as it runs: once it ran out, another worker would start the
        same job again while this one is still at it."""
        keeper = asyncio.create_task(self._renew_forever(record))
        try:
            yield
        finally:
            await cancel_and_wait([keeper])

    async def _renew_forever(self, record: bytes) -> None:
        renew = getattr(self.store, "renew", None)  # optional: see JobStore
        while renew is not None:
            await asyncio.sleep(self.lease / 3)
            try:
                await renew(record, time.time() + self.lease)
            except Exception:
                log.exception("could not renew the lease of a running job; trying again")

    def _count(self, job: Job[Any, Any], outcome: str) -> None:
        if self.app is not None and self.app.metrics is not None:
            self.app.metrics.job_finished(job.name, outcome)

    async def _report(
        self, exc: BaseException, data: dict[str, Any], job: Job[Any, Any], attempt: int, final: bool
    ) -> None:
        """Log a failed run and send it to the ``app.on_error`` hooks, when there is an app."""
        job_id = data.get("id")
        outcome = f"failed after {attempt} attempts" if final else f"failed, retry {attempt} of {job.retries}"
        message, level = f"job {job.name} ({job_id}) {outcome}", logging.ERROR if final else logging.WARNING
        if self.app is None:
            log.log(level, message, exc_info=(type(exc), exc, exc.__traceback__))
        else:
            await self.app.report_error(
                exc, "job", message, level=level, job=job.name, id=job_id, attempt=attempt, final=final
            )


def _dump(record: dict[str, Any]) -> bytes:
    try:
        return json.dumps(to_jsonable_python(record), separators=(",", ":")).encode()
    except Exception as e:  # noqa: BLE001 - whatever cannot be stored is the caller's TypeError
        raise TypeError(f"job arguments must be JSON-compatible (str, numbers, lists, dicts, models): {e}") from None
