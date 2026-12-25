"""Health checks: is the process alive, and can it serve?

::

    @app.health.check
    async def search_index() -> None:       # raise, or return False, when the app cannot serve
        await index.ping()

Two routes, for a load balancer or an orchestrator (Kubernetes, Docker, systemd):

``/_rational/live``
    The process answers. It checks nothing else: a database that is down must not make the
    orchestrator restart a healthy process.
``/_rational/ready``
    The app can serve: the database (when the app has one), the session store, the bus, the page
    snapshot store and the rate limiter's store (when they are not in memory), and every check you
    registered. It answers 503 when one fails and while the server is stopping.

The routes create no session and set no cookie. The body of ``/ready`` names each check and says
whether it passed, nothing more: the reason (an exception, a host name, a connection string) goes to
the ``rational`` log, because anyone who can reach the route can read the body.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, TypeVar, overload

from fastapi import Response
from fastapi.responses import JSONResponse

from .concurrency import maybe_await
from .http import READS

if TYPE_CHECKING:
    from .app import App

log = logging.getLogger("rational")

LIVE_PATH = "/_rational/live"
READY_PATH = "/_rational/ready"
NO_STORE = {"Cache-Control": "no-store"}
PING_KEY = "rational:health:ping"  # never written: reading a missing key is a round trip to the store

Check = Callable[[], Any]
C = TypeVar("C", bound=Callable[..., Any])


@dataclass(frozen=True)
class _Registered:
    fn: Check
    timeout: float | None


class Health:
    """The app's health checks (``app.health``). See the module's documentation.

    ``timeout`` is how many seconds each check may take before it counts as failed, so that a dependency that
    hangs cannot hang the probe. The answer is kept for ``cache_seconds``, so that a crowd of callers
    (or an attacker) cannot make the app query its dependencies once per request.
    """

    def __init__(self, app: App, *, timeout: float = 2.0, cache_seconds: float = 1.0) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be a positive number of seconds")
        self.app = app
        self.timeout = timeout
        self.cache_seconds = cache_seconds
        self._checks: dict[str, _Registered] = {}
        self._failing: set[str] = set()
        self._on_threads: dict[str, asyncio.Task[Any]] = {}  # calls of plain functions that have not ended
        self._lock = asyncio.Lock()
        self._answer: tuple[float, dict[str, bool]] | None = None

    @overload
    def check(self, fn: C) -> C: ...

    @overload
    def check(self, *, name: str | None = None, timeout: float | None = None) -> Callable[[C], C]: ...

    def check(
        self, fn: C | None = None, *, name: str | None = None, timeout: float | None = None
    ) -> C | Callable[[C], C]:
        """Register a readiness check. It passes unless it raises or returns ``False``.

        Plain functions run in a thread. ``name`` defaults to the function's name; ``timeout`` replaces the
        app-wide one for this check.

        Raises:
            ValueError: another check, or one of the built-in ones, has the name.
        """

        def decorator(f: C) -> C:
            key = name or f.__name__
            if key in self._checks or key in self._builtin_names():
                raise ValueError(f"a health check named {key!r} already exists")
            if timeout is not None and timeout <= 0:
                raise ValueError("timeout must be a positive number of seconds")
            self._checks[key] = _Registered(f, timeout)
            return f

        return decorator(fn) if fn is not None else decorator

    def install(self) -> None:
        """Add ``/_rational/live`` and ``/_rational/ready`` to the app."""
        for path, endpoint in ((LIVE_PATH, self.live), (READY_PATH, self.ready)):
            self.app.fastapi.add_api_route(
                path, endpoint, methods=[*READS], include_in_schema=False, response_model=None
            )

    async def live(self) -> Response:
        """The liveness answer: 200 with ``{"status": "ok"}`` whenever the app can respond."""
        return JSONResponse({"status": "ok"}, headers=NO_STORE)

    async def ready(self) -> Response:
        """The readiness answer: 200 if every check passes, 503 if one fails or the app is stopping."""
        if self.app.stopping:  # the orchestrator should send new requests elsewhere
            return JSONResponse({"status": "stopping", "checks": {}}, status_code=503, headers=NO_STORE)
        results = await self.run()
        healthy = all(results.values())
        checks = {name: "ok" if passed else "failed" for name, passed in results.items()}
        body = {"status": "ok" if healthy else "unavailable", "checks": checks}
        return JSONResponse(body, status_code=200 if healthy else 503, headers=NO_STORE)

    async def run(self) -> dict[str, bool]:
        """Run every check at once; each name with whether it passed."""
        async with self._lock:  # callers that arrive while the checks run share their answer
            now = time.monotonic()
            if self._answer is not None and now - self._answer[0] < self.cache_seconds:
                return self._answer[1]
            checks = {**self._builtin(), **self._checks}
            outcomes = await asyncio.gather(*(self._run_one(name, c) for name, c in checks.items()))
            results = dict(zip(checks, outcomes, strict=True))
            self._answer = (time.monotonic(), results)
            return results

    async def _run_one(self, name: str, registered: _Registered) -> bool:
        limit = self.timeout if registered.timeout is None else registered.timeout
        try:
            async with asyncio.timeout(limit):
                outcome = await self._call(name, registered.fn)
        except TimeoutError:
            self._report(name, f"health check {name} did not answer within {limit} s", None)
            return False
        except Exception as exc:  # noqa: BLE001 - whatever it is, the check failed; the detail goes to the log
            self._report(name, f"health check {name} failed", exc)
            return False
        if outcome is False:
            self._report(name, f"health check {name} returned False", None)
            return False
        if name in self._failing:
            self._failing.discard(name)
            log.info("health check %s passes again", name)
        return True

    async def _call(self, name: str, fn: Check) -> Any:
        if inspect.iscoroutinefunction(fn):
            return await fn()
        # A plain function may block, so it runs on a thread. Nothing can stop it there: while it still hangs,
        # later probes wait for the same call instead of taking one more thread each.
        call = self._on_threads.get(name)
        if call is None:
            call = self._on_threads[name] = asyncio.create_task(asyncio.to_thread(fn))
            call.add_done_callback(lambda done: self._finished(name, done))
        return await maybe_await(await asyncio.shield(call))

    def _finished(self, name: str, call: asyncio.Task[Any]) -> None:
        self._on_threads.pop(name, None)
        if not call.cancelled():
            call.exception()  # whoever still waits for it reports it; asyncio must not complain if nobody does

    def _report(self, name: str, message: str, exc: Exception | None) -> None:
        """Log a failure in full when it starts, and quietly while it goes on: probes come every few seconds."""
        first = name not in self._failing
        self._failing.add(name)
        exc_info = (type(exc), exc, exc.__traceback__) if exc is not None else None
        log.log(logging.WARNING if first else logging.DEBUG, message, exc_info=exc_info)

    # -- what the app depends on --------------------------------------------------------------------

    def _builtin_names(self) -> set[str]:
        return set(self._builtin())

    def _builtin(self) -> dict[str, _Registered]:
        """The checks of what the app is configured with, as it is now (``app.limiter`` may be replaced)."""
        from .stores import MemorySessionDriver

        app = self.app
        checks: dict[str, Check] = {"session_store": partial(ping, app.sessions)}
        if app.db is not None:
            checks["database"] = partial(_query, app.db)
        if app.bus is not None:
            checks["bus"] = partial(ping, app.bus)
        if app.resume is not None:
            checks["page_snapshots"] = partial(ping, app.resume.driver)
        if type(app.limiter.driver) is not MemorySessionDriver:  # in memory, there is nothing to reach
            checks["rate_limiter"] = partial(ping, app.limiter.driver)
        return {name: _Registered(fn, None) for name, fn in checks.items()}


async def _query(db: Any) -> None:
    from sqlalchemy import text

    async with db.engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def ping(target: Any) -> None:
    """Round-trip to ``target`` (a session store, a bus or a key-value store); raises if it cannot be reached.

    It calls the target's own ``async def ping()`` when it has one (the Redis classes do, and a custom backend
    can add one). Else it reads a key that is never written, from a key-value store or from the store a
    :class:`~rational.stores.PersistentSessionStore` keeps its sessions in. What stays in the process
    (the default session store, :class:`~rational.bus.MemoryBus`) has nothing to reach.
    """
    own: Callable[[], Awaitable[Any]] | None = getattr(target, "ping", None)
    if own is not None:
        await own()
        return
    driver = getattr(target, "driver", None)
    if driver is not None:
        await ping(driver)
    elif inspect.iscoroutinefunction(getattr(target, "get", None)) and hasattr(target, "cas"):
        await target.get(PING_KEY)
