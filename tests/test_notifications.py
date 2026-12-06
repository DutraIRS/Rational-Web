"""Notifications: kept for the in-app list, announced to open pages, emailed and pushed to devices."""

import asyncio
import logging

import pytest

from rational import App, Page, Text
from rational.bus import MemoryBus
from rational.mail import Mailer, Memory
from rational.notifications import MemoryNotificationStore, NotificationBell, Notifier, SQLNotificationStore
from rational.testing import TestClient
from rational.webpush import PushError

FCM = "https://fcm.googleapis.com/fcm/send/"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(params=["memory", "sql"])
def store(request, tmp_path):
    if request.param == "memory":
        yield MemoryNotificationStore(keep=3)
        return
    pytest.importorskip("aiosqlite")
    sql = SQLNotificationStore(f"sqlite+aiosqlite:///{tmp_path / 'n.db'}", keep=3)
    yield sql
    run(sql.close())


def test_notifications_are_kept_newest_first_with_an_unread_count(store):
    async def go():
        notifier = Notifier(App(), store=store)
        for i in range(4):
            await notifier.send(7, f"Note {i}", url=f"/n/{i}")
            await asyncio.sleep(0.002)  # distinct times
        await notifier.send(8, "Someone else's")
        recent = await notifier.recent(7)
        assert [n.title for n in recent] == ["Note 3", "Note 2", "Note 1"]  # only the newest 3 are kept
        assert recent[0].url == "/n/3" and recent[0].user_id == "7" and not recent[0].read
        assert await notifier.unread(7) == 3 and await notifier.unread(8) == 1
        await notifier.mark_read(7, [recent[0].id])
        assert await notifier.unread(7) == 2 and (await notifier.recent(7, limit=1))[0].read
        await notifier.mark_read(7)
        assert await notifier.unread(7) == 0 and await notifier.unread(8) == 1

    run(go())


def test_a_notifications_url_is_a_path_in_the_app():
    with pytest.raises(ValueError, match="path in the app"):
        run(Notifier(App()).send(1, "Phish", url="https://evil.example"))


def test_an_email_goes_to_the_given_address_with_an_absolute_link():
    app = App()
    mailer = Mailer(app, Memory(), sender="shop@shop.example")
    notifier = Notifier(app, mailer=mailer, base_url="https://shop.example/")
    run(notifier.send(1, "Your order shipped", "It arrives on Friday.", url="/orders/42", email="ada@example.com"))
    run(notifier.send(1, "No email for this one"))
    (email,) = mailer.backend.outbox
    assert email.to == ["ada@example.com"] and email.subject == "Your order shipped"
    assert "It arrives on Friday." in email.html and 'href="https://shop.example/orders/42"' in email.html
    assert ">Open in the app<" in email.html


class FakePush:
    public_key = "BPUBLIC"

    def __init__(self):
        self.sent = []

    def check(self, subscription):
        if not subscription["endpoint"].startswith(FCM):
            raise PushError("not a known push service")
        return subscription

    async def send(self, subscription, message):
        if subscription["endpoint"].endswith("gone"):
            raise PushError("expired", gone=True)
        if subscription["endpoint"].endswith("broken"):
            raise PushError("the service is down")
        self.sent.append((subscription["endpoint"], message))


def sub(name):
    return {"endpoint": FCM + name, "keys": {"p256dh": "p", "auth": "a"}}


def test_each_device_gets_the_push_and_expired_subscriptions_are_forgotten(store, caplog):
    async def go():
        push = FakePush()
        notifier = Notifier(App(), store=store, web_push=push)
        for name in ("phone", "laptop", "gone", "broken"):
            await notifier.subscribe(7, sub(name))
        await notifier.subscribe(8, sub("other"))
        with caplog.at_level(logging.WARNING, logger="rational"):
            n = await notifier.send(7, "Shipped", "Friday", url="/orders/1")
        message = {"title": "Shipped", "body": "Friday", "url": "/orders/1", "tag": n.id}
        assert sorted(push.sent) == [(FCM + "laptop", message), (FCM + "phone", message)]
        endpoints = sorted(s["endpoint"] for s in await store.subscriptions("7"))
        assert endpoints == [FCM + "broken", FCM + "laptop", FCM + "phone"]  # "gone" is forgotten
        assert "the service is down" in caplog.text
        push.sent.clear()
        await notifier.send(7, "Quiet", push=False)
        assert push.sent == []

    run(go())


def test_a_subscription_must_be_at_a_push_service_and_a_refusal_says_so(caplog):
    notifier = Notifier(App(), web_push=FakePush())
    with caplog.at_level(logging.WARNING, logger="rational"), pytest.raises(PushError, match="unavailable"):
        run(notifier.subscribe(1, {"endpoint": "https://evil.example/x", "keys": {}}))
    assert "not a known push service" in caplog.text  # the reason is for the log, not the visitor
    with pytest.raises(PushError, match="blocked") as blocked:
        run(notifier.subscribe(1, {"error": "NotAllowedError"}))
    assert blocked.value.message.key == "rw.push.blocked"
    with pytest.raises(PushError, match="unavailable"):
        run(notifier.subscribe(1, {"error": "NotSupportedError"}))
    with pytest.raises(RuntimeError, match="web_push"):
        Notifier(App()).subscribe_button("Turn on", on_subscribe=print)


def test_open_pages_hear_of_new_notifications_on_every_worker():
    async def go():
        bus, store = MemoryBus(), MemoryNotificationStore()
        here, there = Notifier(App(bus=bus), store=store), Notifier(App(bus=bus), store=store)
        heard = []
        stop = await there.listen(7, lambda: heard.append("there"))
        await here.listen(7, lambda: heard.append("here"))
        await here.listen(8, lambda: heard.append("not for 8"))
        await here.send(7, "Hello")
        assert sorted(heard) == ["here", "there"]
        stop()
        heard.clear()
        await here.mark_read(7)
        assert heard == ["here"]

    run(go())


def test_the_bell_shows_the_unread_count_to_a_signed_in_user():
    app = App()
    notifier = Notifier(app)

    @app.page("/")
    class Home(Page):
        def render(self):
            return [NotificationBell(notifier=notifier, href="/inbox"), Text("Home")]

    @app.page("/login")
    class Login(Page):
        def mount(self):
            self.context.session.login(7)

        def render(self):
            return Text("in")

    client = TestClient(app)
    assert client.open("/").dom.find_all("a") == []  # nobody signed in: no bell
    client.open("/login")
    (bell,) = client.open("/").dom.find_all("a")
    assert bell.get("href") == "/inbox" and bell.get("aria-label") == "Notifications"
    run(notifier.send(7, "One"))
    run(notifier.send(7, "Two"))
    (bell,) = client.open("/").dom.find_all("a")
    assert bell.get("aria-label") == "Notifications, 2 unread" and "2" in bell.text


def test_the_subscribe_button_carries_the_servers_key():
    import json

    notifier = Notifier(App(), web_push=FakePush())
    node = notifier.subscribe_button("Turn on notifications", on_subscribe=print)
    assert node.tag == "button" and json.loads(node.attr("data-rw-push")) == {"key": "BPUBLIC"}
    assert [event for event, _ in node.events] == ["subscribe"]
