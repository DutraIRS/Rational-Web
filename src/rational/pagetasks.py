"""The background tasks of one page view (``Component.run_task``), each owned by the component that started it."""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any

from ._tracking import current_frame

if TYPE_CHECKING:
    from .runtime import PageRuntime


class PageTasks:
    """Start tasks for a page's components, report what they raise, and cancel them with their owner."""

    def __init__(self, runtime: PageRuntime) -> None:
        self._runtime = runtime
        self.running: dict[asyncio.Task[None], str] = {}  # each task, and the id of the component that owns it

    def __bool__(self) -> bool:
        return bool(self.running)

    def start(
        self, owner: str, fn: Callable[..., Coroutine[Any, Any, Any]], args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> asyncio.Task[None]:
        """Run ``fn(*args, **kwargs)`` on the event loop for the component ``owner``, outside any render."""
        ctx = contextvars.copy_context()
        ctx.run(current_frame.set, None)
        task = asyncio.get_running_loop().create_task(self._run(fn, args, kwargs), context=ctx)
        self.running[task] = owner
        task.add_done_callback(self.running.pop)
        return task

    async def _run(
        self, fn: Callable[..., Coroutine[Any, Any, Any]], args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> None:
        try:
            await fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - reported, not raised into the event loop
            await self._runtime.report(exc, f"error in background task {getattr(fn, '__qualname__', fn)}")

    def cancel_owned_by(self, owner: str) -> None:
        """Cancel the tasks of the component ``owner``, which is leaving the page."""
        for task, cid in list(self.running.items()):
            if cid == owner:
                task.cancel()

    def cancel_all(self) -> None:
        """Cancel every task: the page view is gone."""
        for task in list(self.running):
            task.cancel()
