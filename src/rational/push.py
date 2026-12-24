"""``PushChannel``: a page view's push streams (server-sent events or a WebSocket).

Background tasks, and sessions changed in another tab, change a page's state outside any event. The
channel re-renders the page a moment later, so a burst of changes becomes one batch, and sends the
patches to each open stream.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Any

from .errors import Redirect

if TYPE_CHECKING:
    from .runtime import PageRuntime

PUSH_COALESCE_SECONDS = 0.03
MAX_STREAMS_PER_PAGE = 4
SUBSCRIBER_QUEUE_SIZE = 256

Batch = dict[str, Any]
Queue = asyncio.Queue[Batch | None]  # one stream's batches; None ends the stream


class PushChannel:
    """The open streams of one page view, and the batches waiting for them."""

    def __init__(self, runtime: PageRuntime) -> None:
        self.runtime = runtime
        self.subscribers: set[Queue] = set()
        self._scheduled = False
        self._tasks: set[asyncio.Task[None]] = set()

    def keep(self, task: asyncio.Task[None]) -> None:
        """Hold a reference to ``task`` until it is done (the event loop only keeps a weak one)."""
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def schedule(self) -> None:
        """Push what changed, a moment from now."""
        if self._scheduled or self.runtime.closed:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # a state change from a plain thread: the next event delivers it
            return
        self._scheduled = True
        self.keep(loop.create_task(self._push()))

    async def _push(self) -> None:
        await asyncio.sleep(PUSH_COALESCE_SECONDS)  # coalesce bursts of changes into one batch
        self._scheduled = False
        runtime = self.runtime
        if not self.subscribers or runtime.closed:
            return  # changes stay dirty and go out when a stream connects
        try:
            async with contextlib.AsyncExitStack() as stack:
                # Same order as event handling (session, then page), so the two can never deadlock.
                if runtime.session is not None:
                    await stack.enter_async_context(runtime.session.lock)
                await stack.enter_async_context(runtime.lock)
                runtime.refresh_session_state()
                if not runtime.dirty and not runtime.actions and not runtime.pending_watch:
                    return
                try:
                    patches = await runtime.flush()
                except Redirect as target:  # a render that sends the visitor elsewhere, as in an event's reply
                    runtime.resend()
                    runtime.add_action({"op": "navigate", "url": target.url})
                    patches = []
                runtime.seq += 1
                self.publish(runtime.batch(patches))
                app = runtime.context.app
                if app is not None and app.resume is not None:
                    await app.resume.advance(runtime, expect_revision=runtime.revision)
        except Exception as exc:  # noqa: BLE001 - reported; the next push sends the whole page
            runtime.resend()
            await runtime.report(exc, "error while pushing page updates")

    def publish(self, batch: Batch | None) -> None:
        """Send ``batch`` to every open stream; ``None`` ends them."""
        for queue in list(self.subscribers):
            try:
                queue.put_nowait(batch)
            except asyncio.QueueFull:
                # A client that cannot keep up must resync from scratch.
                self.subscribers.discard(queue)
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(None)

    def subscribe(self) -> Queue | None:
        """A queue for a new stream; ``None`` if the page is gone or has too many streams open."""
        if self.runtime.closed or len(self.subscribers) >= MAX_STREAMS_PER_PAGE:
            return None
        queue: Queue = asyncio.Queue(SUBSCRIBER_QUEUE_SIZE)
        self.subscribers.add(queue)
        self.schedule()  # deliver anything that changed before the stream connected
        return queue

    def unsubscribe(self, queue: Queue) -> None:
        """Stop sending batches to ``queue``."""
        self.subscribers.discard(queue)
