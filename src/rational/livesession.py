"""Live sessions across workers: a session saved on one worker wakes the pages showing it on the others.

``PersistentSessionStore`` calls :meth:`SessionSync.announce` after each write; every worker that holds
a page or socket following that session reloads the record and re-renders what reads it. Messages
carry a hash of the session id, never the id itself, so a subscriber to a shared Redis learns no tokens.
"""

from __future__ import annotations

import logging
import weakref
from typing import TYPE_CHECKING

from .session import Session, hashed_id

if TYPE_CHECKING:
    from .app import App

log = logging.getLogger("rational")

SESSION_CHANNEL = "rational:sessions"  # bus channel: "<worker> <hashed session id>" after each session write


class SessionSync:
    """The sessions this worker follows on the app's bus, by hashed id."""

    def __init__(self, app: App) -> None:
        self.app = app
        self._followed: weakref.WeakValueDictionary[str, Session] = weakref.WeakValueDictionary()
        self._subscribed = False

    async def announce(self, session: Session) -> None:
        """``PersistentSessionStore.on_saved``: tell the other workers that ``session`` changed."""
        bus = self.app.bus
        if bus is None:
            return
        try:
            await bus.publish(SESSION_CHANNEL, f"{self.app.bus_origin} {hashed_id(session.id)}")
        except Exception:
            log.exception("could not announce a session change")

    def follow(self, session: Session) -> None:
        """Hear about changes other workers make to ``session`` (a page or socket here shows its data)."""
        if self.app.bus is None:
            return
        self._followed[hashed_id(session.id)] = session
        if not self._subscribed:
            self._subscribed = True
            self.app.background.spawn(self._subscribe())

    def renamed(self, session: Session) -> None:
        """``session`` has a new id (a sign-in or sign-out): announcements now name that one."""
        if session.listeners and self.app.bus is not None:
            self._followed[hashed_id(session.id)] = session

    async def _subscribe(self) -> None:
        bus = self.app.bus
        if bus is None:
            return
        try:
            await bus.subscribe(SESSION_CHANNEL, self._on_changed)
        except Exception:
            self._subscribed = False  # the next page that needs it tries again
            log.exception("could not follow session changes")

    def _on_changed(self, message: str) -> None:
        origin, _, digest = message.partition(" ")
        session = self._followed.get(digest) if origin != self.app.bus_origin else None
        if session is None or hashed_id(session.id) != digest:  # unknown here, or rotated since
            return
        sessions = self.app.sessions
        if session.listeners and sessions.get(session.id) is session:
            self.app.background.spawn(sessions.load(session.id))  # merges the newer record and wakes the pages
