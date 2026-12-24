"""Resumable pages: rebuild a page runtime that the server no longer holds.

After each event the JSON-safe part of a page's state is saved to a driver (memory or Redis, the same
interface the session store uses). If a later event or stream arrives for a page id the process does
not know, because it was evicted, the server restarted or another worker answered, the page is rebuilt:
the route is rendered again, ``mount()`` runs again and the saved state is put back before each
component's first render, so handler ids line up with the ones already in the browser.

How long a snapshot is kept, so that the store holds what can still be used and little else:

* A page nobody has used yet (no event, no stream) keeps its snapshot for ``UNUSED_TTL`` (one hour).
  Its first event or stream extends that to the full ``ttl`` (a day by default).
* A page view dropped because its session or address is over its quota loses its snapshot too. Else the
  quotas would bound memory while one client filled the store.
* When a session gets a new id (sign-in, sign-out), the snapshots of its page views are deleted: they
  name the old id, so nothing could resume them, and they would hold what was typed before.

A snapshot holds state as plain JSON. ``State(..., snapshot=False)`` keeps a value out of it, and
``resumable = False`` on a component keeps all of that component's state out.
"""

from __future__ import annotations

import asyncio
import json
import logging
import weakref
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from fastapi import Request

from . import access
from .http import base_path
from .limits import NEW_VISITOR_TTL
from .runtime import PageRuntime
from .session import hashed_id
from .state import StateMismatch, class_name, json_plain, unsaved
from .styling.compiler import StyleSheet

if TYPE_CHECKING:
    from .app import App
    from .stores import KeyValueStore

log = logging.getLogger("rational")

SNAPSHOT_VERSION = 3  # 2: each component's class is saved with its state; 3: the session id is hashed
UNUSED_TTL = NEW_VISITOR_TTL  # seconds the snapshot of a page nobody has used yet is kept


def _usable(state: dict[str, Any], skip: frozenset[str] | set[str] = frozenset()) -> dict[str, Any]:
    return {k: v for k, v in state.items() if k not in skip and json_plain(v)}


def _revision(raw: bytes) -> int | None:
    """The revision a stored snapshot carries; ``None`` if it is unreadable."""
    try:
        return int(json.loads(raw)["rev"])
    except (ValueError, KeyError, TypeError):
        return None


class PageResumer:
    """Saves snapshots of page views to a store, and rebuilds a page view that the server no longer holds."""

    def __init__(self, app: App, driver: KeyValueStore, ttl: int = 60 * 60 * 24) -> None:
        self.app = app
        self.driver = driver
        self.ttl = ttl
        # Single flight per page id. An entry lives while someone holds or awaits its lock.
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()

    @staticmethod
    def _key(page_id: str) -> str:
        return f"rw:page:{page_id}"

    def _lock_for(self, page_id: str) -> asyncio.Lock:
        lock = self._locks.get(page_id)
        if lock is None:
            lock = self._locks[page_id] = asyncio.Lock()
        return lock

    def snapshot(self, runtime: PageRuntime) -> dict[str, Any] | None:
        """The JSON-safe state to save for a page view, or ``None`` if it has no route or session."""
        if runtime.origin is None or runtime.session is None:
            return None
        components = {}
        unsaved_page_state: set[str] = set()
        for comp in runtime.components.values():
            names, keys = unsaved(type(comp))
            unsaved_page_state |= keys
            if comp.path is None or not comp.resumable:
                continue
            state = _usable(comp._rw_state, names)
            if state:
                components[comp.path] = {"type": class_name(type(comp)), "state": state}
        return {
            "v": SNAPSHOT_VERSION,
            "route": runtime.origin[0],
            "params": runtime.origin[1],
            "sid": hashed_id(runtime.session.id),
            "rev": runtime.revision,
            "seq": runtime.seq,
            "key": runtime.handlers.key,
            "page_state": _usable(runtime.page_state, unsaved_page_state),
            "components": components,
        }

    async def save(self, runtime: PageRuntime, *, expect_revision: int | None = None, ttl: int | None = None) -> bool:
        """Store the page's snapshot. Returns False only if another worker advanced the page first.

        ``ttl`` shortens how long it is kept (a page nobody has used yet; its first event saves it again).

        With ``expect_revision`` the write is a compare-and-swap: it lands only if the stored snapshot
        still has that revision, so two workers holding the same page cannot both advance it. A failing
        driver is logged and does not fail the event.
        """
        snap = self.snapshot(runtime)
        if snap is None:
            return True
        key, raw = self._key(runtime.id), json.dumps(snap, separators=(",", ":")).encode()
        try:
            if expect_revision is None:
                await self.driver.set(key, raw, self.ttl if ttl is None else min(ttl, self.ttl))
                return True
            stored = await self.driver.get(key)
            revision = None if stored is None else _revision(stored)
            if revision is not None and revision > expect_revision:  # older: an earlier save failed
                return False
            runtime.snapshot_kept = True  # an event: the full time from here on
            return await self.driver.cas(key, stored, raw, self.ttl)
        except Exception:
            log.exception("could not save the page snapshot")
            return True

    async def keep(self, runtime: PageRuntime) -> None:
        """The page is in use (its stream opened): keep its snapshot for the full time, not ``UNUSED_TTL``."""
        if runtime.snapshot_kept:
            return
        runtime.snapshot_kept = True
        try:
            await self.driver.touch(self._key(runtime.id), self.ttl)
        except Exception:
            log.exception("could not extend the page snapshot")

    async def forget(self, page_ids: Iterable[str]) -> None:
        """Delete the snapshots of these pages. A failing driver is logged: they expire on their own."""
        for page_id in list(page_ids):
            try:
                await self.driver.delete(self._key(page_id))
            except Exception:
                log.exception("could not delete the page snapshot")
                return

    def forget_soon(self, runtime: PageRuntime) -> None:
        """:meth:`forget` one page from code that cannot wait for it (the page store, dropping a page view)."""
        self.app.background.spawn(self.forget([runtime.id]))

    async def advance(self, runtime: PageRuntime, *, expect_revision: int) -> bool:
        """Save the page after a change. False, with this copy dropped, if another worker advanced it first."""
        if await self.save(runtime, expect_revision=expect_revision):
            return True
        self.app.pages.pop(runtime.id)  # this copy has diverged from the stored one
        runtime.dispose()
        return False

    async def resume(self, request: Request, page_id: str | None, *, rev: int | None = None) -> PageRuntime | None:
        """The live runtime for ``page_id``, rebuilt from its snapshot if this process lacks it or holds
        a copy older than revision ``rev``; ``None`` if the page is unknown."""
        if not page_id:
            return None
        async with self._lock_for(page_id):  # an event and a stream may ask for the same page at once
            live = self.app.pages.get(page_id)
            if live is not None:
                if rev is None or live.revision >= rev:
                    return live
                self.app.pages.pop(page_id)  # outdated: other workers handled the latest events
                async with live.lock:
                    live.dispose()
            try:
                raw = await self.driver.get(self._key(page_id))
                snap = json.loads(raw) if raw else None
            except Exception:
                log.exception("could not read the page snapshot")
                return None
            if not isinstance(snap, dict) or snap.get("v") != SNAPSHOT_VERSION:
                return None
            return await self._rebuild(request, page_id, snap)

    async def _rebuild(self, request: Request, page_id: str, snap: dict[str, Any]) -> PageRuntime | None:
        app = self.app
        route = next((r for r in app.routes.values() if r.path == snap.get("route")), None)
        session = await app.load_session(request)
        if route is None or session is None or hashed_id(session.id) != snap.get("sid"):
            return None
        ctx = await app.context_for(request, session)
        if await access.refusal(ctx, route.auth) is not None:  # signed out, or the role is gone
            return None
        runtime: PageRuntime | None = None
        try:
            page = route.build(snap["params"])
            runtime = PageRuntime(page, ctx, StyleSheet(app.compiler))
            runtime.base = base_path(request)
            runtime.id = page_id
            runtime.origin = (route.path, snap["params"])
            runtime.auth = route.auth
            if "key" in snap:  # not in one that 0.7 or older saved
                runtime.handlers.use_key(snap["key"])
            runtime.page_state.update(snap["page_state"])
            runtime.restore = snap["components"]
            runtime.resuming = True
            await runtime.render_page()
        except Exception as e:
            if runtime is not None:
                runtime.dispose()  # stop what mount() started: nobody would ever see this page view
            if isinstance(e, StateMismatch):  # after a deploy: nothing went wrong, the browser loads the page afresh
                log.info("page %s cannot be resumed: %s", page_id, e)
            else:
                log.exception("could not resume page %s", page_id)
            return None
        runtime.restore = {}
        runtime.resuming = False
        runtime.revision = int(snap["rev"])
        runtime.seq = int(snap["seq"])
        runtime.served = True
        runtime.sheet.drain()  # the browser already holds every rule the old runtime sent
        runtime.sync_session_revision()
        app.pages.put(runtime)  # rebuilt for a browser that sent the session cookie
        app.logging.record("page.resumed", page_id=page_id)
        return runtime
