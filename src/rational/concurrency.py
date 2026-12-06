"""Running event handlers and remote methods: timeouts and thread offload.

``async def`` handlers always run on the event loop. A plain ``def`` handler runs on the loop
too unless thread offload is on, in which case it runs in a worker thread so blocking I/O does
not stall every other request. Either way the session and page locks stay held for the whole
call, so state is still changed by one handler at a time.

Set the defaults on the app (``App(limits=Limits(handler_timeout=...), sync_handlers="thread")``) and override
them per handler with :func:`timeout` and :func:`threaded`.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import logging
import signal
import threading
from collections.abc import Callable, Collection, Coroutine
from typing import Any, Literal, TypeVar, overload

import anyio.to_thread

from . import markers
from .errors import RationalError
from .messages import Message

F = TypeVar("F", bound=Callable[..., Any])

log = logging.getLogger("rational")

SyncHandlers = Literal["loop", "thread"]


async def maybe_await(value: Any) -> Any:
    """``value``, awaited first if it is awaitable: the result of a hook that may be plain or ``async``."""
    if inspect.isawaitable(value):
        return await value
    return value


async def cancel_and_wait(tasks: Collection[asyncio.Task[Any]]) -> None:
    """Cancel ``tasks`` and wait until they have stopped.

    Not ``gather``: if the caller is cancelled meanwhile, ``gather`` raises the tasks' cancellation
    instead of the caller's own, and a cancel scope waiting to catch its own lets that one escape.
    """
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.wait(tasks)


# What servers stop on: Ctrl+C, kill/systemd/docker stop, and Ctrl+Break in a Windows console.
STOP_SIGNALS = tuple(getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGBREAK") if hasattr(signal, name))


class BackgroundTasks:
    """Work the app starts and does not wait for: an email on its way, a session change to announce.

    The event loop keeps only weak references to tasks; this keeps strong ones until each is done, logs
    a failure, and lets the work finish (for a moment) when the app stops.
    """

    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()

    def spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any] | None:
        """Run ``coro`` in the background. ``None`` (and the coroutine closed) without a running loop."""
        try:
            task = asyncio.get_running_loop().create_task(coro)
        except RuntimeError:  # no event loop in this thread
            coro.close()
            return None
        self._tasks.add(task)
        task.add_done_callback(self._reap)
        return task

    def _reap(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("background task failed", exc_info=task.exception())

    async def join(self) -> None:
        """Wait until the work started so far is done (tests use it)."""
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def finish(self, timeout: float) -> None:
        """Let the work finish for up to ``timeout`` seconds, then cancel what is left."""
        if self._tasks:
            _done, pending = await asyncio.wait(self._tasks, timeout=timeout)
            await cancel_and_wait(pending)

    def __len__(self) -> int:
        return len(self._tasks)


def on_stop_signal(callback: Callable[[], object]) -> Callable[[], None]:
    """Call ``callback()`` when the process is told to stop, then whatever handled the signal before (the
    server's own handler, so it still shuts down as it would). Returns a function that undoes this.

    Only the main thread can set signal handlers; elsewhere (a test client's thread) this does nothing.
    Signals handled outside Python, or ignored, are left alone.
    """
    if threading.current_thread() is not threading.main_thread():
        return lambda: None
    previous: dict[int, Any] = {}

    def handler(signum: int, frame: Any) -> None:
        callback()
        before = previous.get(signum)
        if callable(before):
            before(signum, frame)
        elif before == signal.SIG_DFL:  # nobody handled it: end the way the signal ends a process
            signal.signal(signum, signal.SIG_DFL)
            signal.raise_signal(signum)

    for signum in STOP_SIGNALS:
        current = signal.getsignal(signum)
        if current is None or current == signal.SIG_IGN:
            continue
        previous[signum] = current
        signal.signal(signum, handler)

    def undo() -> None:
        for signum, before in previous.items():
            if signal.getsignal(signum) is handler:  # unless someone has replaced ours since
                signal.signal(signum, before)

    return undo


class HandlerTimeout(RationalError):  # noqa: N818 - public name mirrors NotFound, Forbidden
    """A handler or remote method ran longer than its time limit."""

    status = 504
    code = "timeout"

    def default_message(self) -> str:
        """The message shown to the user when none was given."""
        return Message("rw.error.timeout")


def timeout(seconds: float | None) -> Callable[[F], F]:
    """Limit one handler or ``@remote`` method; ``timeout(None)`` removes the app-wide limit.

    A timed-out ``async def`` handler is cancelled. A handler running in a worker thread cannot
    be interrupted: the request is answered with a timeout error, but the thread runs to the end.
    """
    if seconds is not None and seconds <= 0:
        raise ValueError("timeout must be a positive number of seconds or None")

    def decorator(fn: F) -> F:
        setattr(fn, markers.TIMEOUT, seconds)
        return fn

    return decorator


@overload
def threaded(fn: F) -> F: ...
@overload
def threaded(*, enabled: bool = True) -> Callable[[F], F]: ...
def threaded(fn: F | None = None, *, enabled: bool = True) -> F | Callable[[F], F]:
    """Run a plain ``def`` handler in a worker thread (or, with ``enabled=False``, on the loop).

    ``@threaded`` and ``@threaded(enabled=False)`` override ``App(sync_handlers=...)``.
    ``async def`` handlers are unaffected.
    """

    def decorator(target: F) -> F:
        setattr(target, markers.THREADED, enabled)
        return target

    return decorator(fn) if fn is not None else decorator


async def invoke(
    fn: Callable[..., Any],
    args: tuple[Any, ...] = (),
    kwargs: dict[str, Any] | None = None,
    *,
    timeout: float | None = None,
    threads: bool = False,
) -> Any:
    """Call ``fn(*args, **kwargs)`` and await its result, applying the effective limits.

    ``timeout`` and ``threads`` are the app defaults; the decorators above take precedence.
    """
    limit = getattr(fn, markers.TIMEOUT, timeout)
    offload = getattr(fn, markers.THREADED, threads)
    call = functools.partial(fn, *args, **(kwargs or {}))

    async def run() -> Any:
        if offload and not inspect.iscoroutinefunction(fn):
            result = await anyio.to_thread.run_sync(call)
        else:
            result = call()
        return await maybe_await(result)

    if limit is None:
        return await run()
    deadline = asyncio.timeout(limit)
    try:
        async with deadline:
            return await run()
    except TimeoutError:
        if deadline.expired():
            raise HandlerTimeout from None
        raise
