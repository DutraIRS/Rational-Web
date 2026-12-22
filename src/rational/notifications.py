"""Notifications: one call tells a user something in the app, by email and on their devices (web push).

::

    notifier = Notifier(app, mailer=mailer, web_push=web_push, base_url="https://shop.example")

    await notifier.send(user.id, "Your order shipped", "It arrives on Friday.", url="/orders/42", email=user.email)

The notification is kept for the in-app list (``recent``, ``unread``, ``mark_read``), and every page the user
has open hears of it at once: :class:`NotificationBell` shows the unread count and updates by itself. With
``email=``, a message goes to that address too; with ``web_push``, each device the user turned notifications
on for shows it, even with the site closed (:meth:`Notifier.subscribe_button`; the pages need
:class:`~rational.pwa.Pwa`). Subscriptions that expired are forgotten.

Notifications live in this process's memory by default: give ``store=SQLNotificationStore(db)`` to keep them
across restarts and share them between workers (with ``App(bus=...)``, open pages on every worker hear of new
ones).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from .component import Component
from .rendering import h
from .state import State
from .stores import TableSetup
from .styling import Style

if TYPE_CHECKING:
    from .app import App
    from .backend.database import Database
    from .mail import Mailer
    from .rendering.nodes import Node
    from .webpush import WebPush

MAX_DEVICES = 20  # push subscriptions kept per user

log = logging.getLogger("rational")

CHANNEL = "rational:notifications"
BADGE = Style(
    display="inline-flex",
    align="center",
    justify="center",
    min_width="1.25rem",
    padding_x="xs",
    border_radius="full",
    background="danger",
    color="on_danger",
    font_size="xs",
    font_weight="bold",
)


@dataclass(frozen=True)
class Notification:
    """One notification of one user. ``url`` is a path in the app to open from it."""

    id: str
    user_id: str
    title: str
    body: str = ""
    url: str | None = None
    created_at: float = 0.0
    read: bool = False


class NotificationStore(Protocol):
    """Where notifications and push subscriptions are kept. User ids are text."""

    async def add(self, notification: Notification) -> None:
        """Keep ``notification``."""
        ...

    async def recent(self, user_id: str, *, limit: int) -> list[Notification]:
        """The user's newest notifications first, at most ``limit``."""
        ...

    async def unread(self, user_id: str) -> int:
        """How many of the user's notifications are unread."""
        ...

    async def mark_read(self, user_id: str, ids: Sequence[str] | None) -> None:
        """Mark these of the user's notifications read (``None``: all of them)."""
        ...

    async def add_subscription(self, user_id: str, subscription: dict[str, Any]) -> None:
        """Keep a device's push subscription for the user (replacing one with the same endpoint)."""
        ...

    async def subscriptions(self, user_id: str) -> list[dict[str, Any]]:
        """The user's push subscriptions."""
        ...

    async def remove_subscription(self, endpoint: str) -> None:
        """Forget the subscription at ``endpoint`` (it expired, or the user turned it off)."""
        ...

    async def close(self) -> None:
        """Let go of connections: the app is stopping."""
        ...


class MemoryNotificationStore:
    """Notifications in this process's memory: the newest ``keep`` of each user, gone on restart."""

    def __init__(self, *, keep: int = 200) -> None:
        self.keep = keep
        self._items: dict[str, OrderedDict[str, Notification]] = {}
        self._subscriptions: dict[str, tuple[str, dict[str, Any]]] = {}  # endpoint -> (user, subscription)

    async def add(self, notification: Notification) -> None:
        """Keep ``notification``; past ``keep``, the user's oldest goes."""
        items = self._items.setdefault(notification.user_id, OrderedDict())
        items[notification.id] = notification
        while len(items) > self.keep:
            items.popitem(last=False)

    async def recent(self, user_id: str, *, limit: int) -> list[Notification]:
        """The user's newest notifications first."""
        return list(reversed(self._items.get(user_id, {}).values()))[:limit]

    async def unread(self, user_id: str) -> int:
        """How many of the user's notifications are unread."""
        return sum(not n.read for n in self._items.get(user_id, {}).values())

    async def mark_read(self, user_id: str, ids: Sequence[str] | None) -> None:
        """Mark notifications read."""
        items = self._items.get(user_id, OrderedDict())
        for key in list(items) if ids is None else ids:
            if key in items:
                n = items[key]
                items[key] = Notification(n.id, n.user_id, n.title, n.body, n.url, n.created_at, read=True)

    async def add_subscription(self, user_id: str, subscription: dict[str, Any]) -> None:
        """Keep a device's subscription."""
        self._subscriptions[subscription["endpoint"]] = (user_id, subscription)

    async def subscriptions(self, user_id: str) -> list[dict[str, Any]]:
        """The user's subscriptions."""
        return [sub for owner, sub in self._subscriptions.values() if owner == user_id]

    async def remove_subscription(self, endpoint: str) -> None:
        """Forget a subscription."""
        self._subscriptions.pop(endpoint, None)

    async def close(self) -> None:
        """Nothing to let go of: everything is in this process."""


class SQLNotificationStore:
    """Notifications and push subscriptions in a SQL database (``pip install "rational[db]"``). The tables are
    created on first use; each user keeps their newest ``keep`` notifications."""

    def __init__(self, database: str | Database, *, prefix: str = "rational_", keep: int = 200) -> None:
        try:
            from sqlalchemy import Boolean, Column, Float, MetaData, String, Table, Text
        except ImportError as e:
            raise ImportError("SQLNotificationStore needs SQLAlchemy: pip install 'rational[db]'") from e
        from .backend.database import Database

        self._owns_db = isinstance(database, str)  # a Database passed in belongs to whoever made it
        self.db = Database(database) if isinstance(database, str) else database
        self.keep = keep
        metadata = MetaData()
        self.items = Table(
            f"{prefix}notifications",
            metadata,
            Column("id", String(32), primary_key=True),
            Column("user_id", String(255), nullable=False, index=True),
            Column("title", Text, nullable=False),
            Column("body", Text, nullable=False),
            Column("url", Text),
            Column("created_at", Float(precision=53), nullable=False, index=True),
            Column("read", Boolean, nullable=False, default=False),
        )
        self.subs = Table(
            f"{prefix}push_subscriptions",
            metadata,
            Column("endpoint", String(1024), primary_key=True),
            Column("user_id", String(255), nullable=False, index=True),
            Column("data", Text, nullable=False),
        )
        self._setup = TableSetup(self.db, metadata)

    async def add(self, notification: Notification) -> None:
        """Keep ``notification``, and drop the user's notifications past the newest ``keep``."""
        from sqlalchemy import delete, insert, select

        await self._setup()
        t = self.items
        async with self.db.engine.begin() as conn:
            await conn.execute(insert(t).values(**notification.__dict__))
            newest = select(t.c.id).where(t.c.user_id == notification.user_id).order_by(t.c.created_at.desc())
            kept = [row[0] for row in await conn.execute(newest.limit(self.keep))]
            await conn.execute(delete(t).where(t.c.user_id == notification.user_id, t.c.id.not_in(kept)))

    async def recent(self, user_id: str, *, limit: int) -> list[Notification]:
        """The user's newest notifications first."""
        from sqlalchemy import select

        await self._setup()
        t = self.items
        query = select(t).where(t.c.user_id == user_id).order_by(t.c.created_at.desc()).limit(limit)
        async with self.db.engine.connect() as conn:
            return [Notification(**row._mapping) for row in await conn.execute(query)]

    async def unread(self, user_id: str) -> int:
        """How many of the user's notifications are unread."""
        from sqlalchemy import func, select

        await self._setup()
        t = self.items
        async with self.db.engine.connect() as conn:
            query = select(func.count()).where(t.c.user_id == user_id, t.c.read.is_(False))
            return int((await conn.execute(query)).scalar_one())

    async def mark_read(self, user_id: str, ids: Sequence[str] | None) -> None:
        """Mark notifications read."""
        from sqlalchemy import update

        await self._setup()
        t = self.items
        query = update(t).where(t.c.user_id == user_id).values(read=True)
        if ids is not None:
            query = query.where(t.c.id.in_(list(ids)))
        async with self.db.engine.begin() as conn:
            await conn.execute(query)

    async def add_subscription(self, user_id: str, subscription: dict[str, Any]) -> None:
        """Keep a device's subscription, replacing the row with the same endpoint."""
        from sqlalchemy import delete, insert

        await self._setup()
        t = self.subs
        async with self.db.engine.begin() as conn:
            await conn.execute(delete(t).where(t.c.endpoint == subscription["endpoint"]))
            row = {"endpoint": subscription["endpoint"], "user_id": user_id, "data": json.dumps(subscription)}
            await conn.execute(insert(t).values(**row))

    async def subscriptions(self, user_id: str) -> list[dict[str, Any]]:
        """The user's subscriptions."""
        from sqlalchemy import select

        await self._setup()
        t = self.subs
        async with self.db.engine.connect() as conn:
            return [json.loads(row[0]) for row in await conn.execute(select(t.c.data).where(t.c.user_id == user_id))]

    async def remove_subscription(self, endpoint: str) -> None:
        """Forget a subscription."""
        from sqlalchemy import delete

        await self._setup()
        async with self.db.engine.begin() as conn:
            await conn.execute(delete(self.subs).where(self.subs.c.endpoint == endpoint))

    async def close(self) -> None:
        """Close the database's connections if it was made here (from a URL)."""
        if self._owns_db:
            self._owns_db = False
            await self.db.dispose()


class Notifier:
    """Sends notifications: kept for the in-app list, announced to open pages, by email and by web push.

    ``mailer`` sends the emails and ``base_url`` makes their links absolute. ``web_push`` sends to devices.
    """

    def __init__(
        self,
        app: App,
        *,
        store: NotificationStore | None = None,
        mailer: Mailer | None = None,
        web_push: WebPush | None = None,
        base_url: str | None = None,
    ) -> None:
        self.app = app
        self.store: NotificationStore = store if store is not None else MemoryNotificationStore()
        self.mailer = mailer
        self.web_push = web_push
        self.base_url = (base_url or "").rstrip("/")
        self._listeners: dict[str, set[Callable[[], None]]] = {}
        self._bus_unsubscribe: Any = None
        app.on_shutdown(self.close)

    async def close(self) -> None:
        """Stop following the bus and close the store (done when the app stops)."""
        unsubscribe, self._bus_unsubscribe = self._bus_unsubscribe, None
        if callable(unsubscribe):
            await unsubscribe()
        await self.store.close()

    async def send(
        self,
        user_id: Any,
        title: str,
        body: str = "",
        *,
        url: str | None = None,
        email: str | None = None,
        push: bool = True,
    ) -> Notification:
        """Notify ``user_id``: keep the notification, update their open pages, email ``email`` if given and
        push to their devices (unless ``push=False``). A failed email or push is logged, not raised."""
        from .http import is_local_path

        if url is not None and not is_local_path(url):
            raise ValueError(f"url is a path in the app, like '/orders/42', not {url!r}")
        user = str(user_id)
        notification = Notification(secrets.token_hex(8), user, title, body, url, time.time())
        await self.store.add(notification)
        await self._announce(user)
        if email is not None and self.mailer is not None:
            try:
                await self.mailer.send(email, title, self.email_body(notification))
            except Exception:
                log.exception("notification email to user %s failed", user)
        if push and self.web_push is not None:
            await self._push(notification)
        return notification

    def email_body(self, notification: Notification) -> Node:
        """The email for a notification: its text and a link. Override to change it."""
        from .components.basic import ButtonLink, Heading, Text
        from .components.layout import Column
        from .messages import Message

        label = Message("rw.notifications.open")
        link = ButtonLink(label, href=self.base_url + notification.url) if notification.url else None
        return Column(
            Heading(notification.title, level=2), Text(notification.body) if notification.body else None, link
        )

    async def recent(self, user_id: Any, *, limit: int = 20) -> list[Notification]:
        """The user's newest notifications, for the in-app list."""
        return await self.store.recent(str(user_id), limit=limit)

    async def unread(self, user_id: Any) -> int:
        """How many of the user's notifications are unread."""
        return await self.store.unread(str(user_id))

    async def mark_read(self, user_id: Any, ids: Sequence[str] | None = None) -> None:
        """Mark these notifications read (default: all of the user's), and update their open pages."""
        await self.store.mark_read(str(user_id), ids)
        await self._announce(str(user_id))

    # -- web push ----------------------------------------------------------------------------------------

    def subscribe_button(self, label: str, *, on_subscribe: Callable[..., Any], **attrs: Any) -> Node:
        """A button that asks the browser for permission to notify and subscribes this device. Its handler
        receives the subscription: give it to :meth:`subscribe` with the signed-in user's id."""
        if self.web_push is None:
            raise RuntimeError("subscribe_button needs Notifier(web_push=WebPush(...))")
        spec = json.dumps({"key": self.web_push.public_key}, separators=(",", ":"))
        return h("button", label, type="button", data_rw_push=spec, on_subscribe=on_subscribe, **attrs)

    async def subscribe(self, user_id: Any, subscription: Any) -> None:
        """Keep the device's subscription for ``user_id``.

        Raises:
            PushError: the browser refused (``subscription["error"]``), or the subscription is not at a known push
                service (logged). Its message, in the visitor's language, is shown next to the button if the
                handler lets it through.
        """
        from .webpush import PushError

        if self.web_push is None:
            raise RuntimeError("subscribe needs Notifier(web_push=WebPush(...))")
        from .messages import Message

        if isinstance(subscription, dict) and "error" in subscription:
            denied = subscription.get("error") == "NotAllowedError"
            raise PushError(Message("rw.push.blocked" if denied else "rw.push.unavailable"))
        try:
            checked = self.web_push.check(subscription)
        except PushError as e:
            log.warning("refused a push subscription for user %s: %s", user_id, e)
            raise PushError(Message("rw.push.unavailable")) from None
        user = str(user_id)
        others = [s["endpoint"] for s in await self.store.subscriptions(user) if s["endpoint"] != checked["endpoint"]]
        for endpoint in others[: max(0, len(others) + 1 - MAX_DEVICES)]:  # each one costs a request per notification
            await self.store.remove_subscription(endpoint)
        await self.store.add_subscription(user, checked)

    async def unsubscribe(self, endpoint: str) -> None:
        """Forget a device's subscription."""
        await self.store.remove_subscription(endpoint)

    async def _push(self, notification: Notification) -> None:
        message = {
            "title": notification.title,
            "body": notification.body,
            "url": notification.url,
            "tag": notification.id,
        }
        devices = await self.store.subscriptions(notification.user_id)
        await asyncio.gather(*(self._push_to(device, message, notification.user_id) for device in devices))

    async def _push_to(self, subscription: dict[str, Any], message: dict[str, Any], user: str) -> None:
        """Push to one device. Never raises: what a browser subscribed with must not stop the sender's work."""
        from .webpush import PushError

        assert self.web_push is not None
        try:
            await self.web_push.send(subscription, message)
        except PushError as e:
            if e.gone:
                await self.store.remove_subscription(subscription["endpoint"])
            else:
                log.warning("web push to user %s failed: %s", user, e)
        except Exception:
            log.exception("web push to user %s failed", user)

    # -- open pages ----------------------------------------------------------------------------------------

    async def listen(self, user_id: Any, callback: Callable[[], None]) -> Callable[[], None]:
        """Call ``callback()`` whenever the user's notifications change, on this worker or (with a bus)
        another. Returns the function that stops it."""
        await self._follow_bus()
        user = str(user_id)
        self._listeners.setdefault(user, set()).add(callback)

        def stop() -> None:
            listeners = self._listeners.get(user)
            if listeners is not None:
                listeners.discard(callback)
                if not listeners:
                    del self._listeners[user]

        return stop

    async def _announce(self, user: str) -> None:
        self._wake(user)
        if self.app.bus is not None:
            await self.app.bus.publish(CHANNEL, f"{self.app.bus_origin} {user}")

    def _wake(self, user: str) -> None:
        for callback in list(self._listeners.get(user, ())):
            try:
                callback()
            except Exception:
                log.exception("notification listener failed")

    async def _follow_bus(self) -> None:
        if self.app.bus is None or self._bus_unsubscribe is not None:
            return
        self._bus_unsubscribe = True  # claimed: a second listen() does not subscribe again

        def relay(message: str) -> None:
            origin, _, user = message.partition(" ")
            if origin != self.app.bus_origin:
                self._wake(user)

        self._bus_unsubscribe = await self.app.bus.subscribe(CHANNEL, relay)


class NotificationBell(Component):
    """A link to the notifications page, with the signed-in user's unread count, kept up to date.

        NotificationBell(notifier=notifier, href="/notifications")

    It renders nothing for a visitor who is not signed in. ``label`` is what the link shows (default: a bell);
    screen readers hear "Notifications" and the count, in the visitor's language.
    """

    notifier: Notifier
    href: str = "/notifications"
    label: str = "🔔"
    count = State(0)

    async def mount(self) -> None:
        """Read the unread count, then follow it."""
        user = self.context.session.user if self.context.peek_session() else None
        if user is None:
            return
        self.count = await self.notifier.unread(user)
        self.run_task(self._follow, user)

    async def _follow(self, user: Any) -> None:
        changed = asyncio.Event()
        stop = await self.notifier.listen(user, changed.set)
        try:
            while True:
                await changed.wait()
                changed.clear()
                self.count = await self.notifier.unread(user)
        finally:
            with contextlib.suppress(Exception):
                stop()

    def render(self) -> Node | None:
        """The link, and the count when there are unread notifications."""
        from .messages import render_text

        if (self.context.session.user if self.context.peek_session() else None) is None:
            return None
        count = self.count
        badge = h("span", str(count) if count < 100 else "99+", style=BADGE, aria_hidden="true") if count else None
        name = render_text("rw.notifications.unread", count=count) if count else render_text("rw.notifications.label")
        return h("a", h("span", self.label, aria_hidden="true"), badge, href=self.href, aria_label=name)
