"""``PageStore``: the live page views a process holds, in two pools, with a quota per session and per address."""

from __future__ import annotations

import logging
import math
import time
from collections import OrderedDict
from collections.abc import Callable

from .limits import Limits
from .runtime import PageRuntime
from .session import TTLStore

log = logging.getLogger("rational")

QUOTA_WARNING_SECONDS = 60.0  # at most one warning in this long about an address over its quota


class PageStore:
    """Live page views by id, dropped after ``page_ttl`` idle seconds or when a pool is full.

    A first-time visitor's page view goes to a smaller pool and moves to the main one when the browser
    proves it kept the session cookie (its first event or stream), so anonymous requests only push out
    each other. One session holds at most ``pages_per_session`` page views: past that, its own oldest
    goes. One address holds at most ``pages_per_ip`` across both pools: past that, the one it used least
    recently goes, so a few addresses that open session after session cannot fill the main pool either.
    See :mod:`rational.limits`.

    ``on_dropped`` is called with each page view a quota lets go of: it is gone for good, unlike one that
    only expired or made room in a full pool, which a page snapshot may bring back.
    """

    def __init__(self, limits: Limits) -> None:
        self._main: TTLStore[PageRuntime] = TTLStore(limits.page_ttl, limits.max_pages, on_evict=self._evicted)
        self._new: TTLStore[PageRuntime] = TTLStore(limits.page_ttl, limits.max_new_pages, on_evict=self._evicted)
        self.per_session = limits.pages_per_session
        self.per_address = limits.pages_per_ip
        # Each address's page views, least recently used first. An entry lasts as long as its page view is held.
        self._by_address: dict[str, OrderedDict[str, None]] = {}
        self._warned = -math.inf
        self.on_dropped: Callable[[PageRuntime], None] | None = None

    def get(self, page_id: str | None) -> PageRuntime | None:
        """The page view with this id, or ``None``. Looking it up counts as using it."""
        runtime = self._main.get(page_id)
        if runtime is None:
            runtime = self._new.get(page_id)
        if runtime is not None and (held := self._held_by(runtime)) is not None and runtime.id in held:
            held.move_to_end(runtime.id)
        return runtime

    def put(self, runtime: PageRuntime, *, new: bool = False) -> None:
        """Hold ``runtime``; ``new``: its session was created by this request (a first-time visitor)."""
        (self._new if new else self._main).put(runtime.id, runtime)
        self._count_for_session(runtime)
        self._count_for_address(runtime)

    def _count_for_session(self, runtime: PageRuntime) -> None:
        session = runtime.session
        if session is None:
            return
        session.pages[runtime.id] = None
        while len(session.pages) > self.per_session:
            oldest = next(iter(session.pages))
            del session.pages[oldest]
            self._drop(oldest)

    def _count_for_address(self, runtime: PageRuntime) -> None:
        if self.per_address is None or runtime.address is None:
            return
        held = self._by_address.setdefault(runtime.address, OrderedDict())
        held[runtime.id] = None
        held.move_to_end(runtime.id)
        if len(held) > self.per_address:
            self._warn(runtime.address)
        while len(held) > self.per_address:
            least_recent, _ = held.popitem(last=False)
            self._drop(least_recent)

    def _warn(self, address: str) -> None:
        now = time.monotonic()
        if now - self._warned < QUOTA_WARNING_SECONDS:
            return
        self._warned = now
        log.warning(
            "%s holds %d page views, the most one address may (Limits.pages_per_ip): the ones it used least "
            "recently are dropped. If this is your reverse proxy's address, run with --prod and list the proxy "
            "in FORWARDED_ALLOW_IPS, so that each visitor's own address is counted",
            address,
            self.per_address,
        )

    def _held_by(self, runtime: PageRuntime) -> OrderedDict[str, None] | None:
        return None if runtime.address is None else self._by_address.get(runtime.address)

    def _forget(self, runtime: PageRuntime) -> None:
        """``runtime`` is no longer held: it no longer counts for its address."""
        held = self._held_by(runtime)
        if held is None:
            return
        held.pop(runtime.id, None)
        if not held and runtime.address is not None:
            del self._by_address[runtime.address]

    def _evicted(self, runtime: PageRuntime) -> None:
        self._forget(runtime)
        runtime.dispose_when_free()

    def _drop(self, page_id: str) -> None:
        """Over a quota: let go of this page view for good."""
        runtime = self.pop(page_id)
        if runtime is None:
            return
        if self.on_dropped is not None:
            self.on_dropped(runtime)
        runtime.dispose_when_free()

    def promote(self, runtime: PageRuntime) -> None:
        """The browser came back with the session cookie: keep the page view in the main pool."""
        if self._new.pop(runtime.id) is not None:
            self._main.put(runtime.id, runtime)

    def pop(self, page_id: str) -> PageRuntime | None:
        """Remove a page view without disposing of it."""
        runtime = self._main.pop(page_id)
        if runtime is None:
            runtime = self._new.pop(page_id)
        if runtime is not None:
            self._forget(runtime)
        return runtime

    def sweep(self) -> int:
        """Drop the page views that sat idle too long; returns how many went."""
        return self._main.sweep() + self._new.sweep()

    def clear(self) -> None:
        """Dispose of every page view (the app is shutting down)."""
        self._main.clear()
        self._new.clear()

    def values(self) -> list[PageRuntime]:
        """Every page view held, in both pools."""
        return self._main.values() + self._new.values()

    def sizes(self) -> dict[str, int]:
        """How many page views each pool holds (for metrics)."""
        return {"main": len(self._main), "new": len(self._new)}

    def __len__(self) -> int:
        return len(self._main) + len(self._new)
