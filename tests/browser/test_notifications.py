"""Notifications in a real browser: the bell updates live, a push is shown, a device subscribes."""

import asyncio
import concurrent.futures
import json

import pytest

pytest.importorskip("cryptography")

from rational import App, Button, Column, Page, State, Text
from rational.notifications import NotificationBell, Notifier
from rational.pwa import Pwa
from rational.webpush import PushError, WebPush, new_vapid_key
from tests.browser._support import collect_errors, serve

pytestmark = pytest.mark.browser

FCM = "https://fcm.googleapis.com/fcm/send/test-device"
KEYS = {"p256dh": "B" + "A" * 86, "auth": "A" * 22}  # 65 and 16 bytes, as a browser sends them
SUBSCRIPTION = {"endpoint": FCM, "expirationTime": None, "keys": KEYS}
# Headless Chromium has no push service to subscribe with: the browser's subscribe() answers this instead.
FAKE_SUBSCRIBE = (
    "PushManager.prototype.subscribe = async function (options) {"
    "  window.subscribedWith = options.applicationServerKey.byteLength;"
    f"  return {{ toJSON: () => ({json.dumps(SUBSCRIPTION)}) }};"
    "};"
)


@pytest.fixture(scope="module")
def site():
    app = App(title="Shop", secret_key="k" * 32)
    Pwa(app)
    notifier = Notifier(app, web_push=WebPush(private_key=new_vapid_key(), contact="mailto:a@shop.example"))

    @app.page("/")
    class Home(Page):
        def mount(self):
            self.context.session.login(7)

        def render(self):
            return Column(NotificationBell(notifier=notifier, href="/inbox"), Text("Home"))

    @app.page("/send")
    class Send(Page):
        async def notify(self):
            await notifier.send(7, "Your order shipped", push=False)

        def render(self):
            return Button("Notify me", on_click=self.notify)

    @app.page("/devices")
    class Devices(Page):
        message = State("")

        async def subscribed(self, subscription: dict):
            try:
                await notifier.subscribe(7, subscription)
            except PushError as e:
                self.message = str(e)
                return
            self.message = "Subscribed"

        def render(self):
            return Column(
                notifier.subscribe_button("Turn on notifications", on_subscribe=self.subscribed),
                Text(self.message, id="message"),
            )

    server, thread, url = serve(app)
    yield url, notifier
    server.should_exit = True
    thread.join(timeout=5)


def chromium_only(browser):
    if browser.browser_type.name != "chromium":
        pytest.skip("uses Chromium DevTools")


def test_the_bell_counts_a_notification_sent_from_another_tab(browser, site):
    url, _ = site
    context = browser.new_context()
    home = context.new_page()
    errors = collect_errors(home)
    home.goto(url)
    home.wait_for_function("window.rational !== undefined")
    bell = home.get_by_role("link", name="Notifications")
    assert bell.get_attribute("aria-label") == "Notifications"
    other = context.new_page()
    other.goto(url + "/send")
    other.wait_for_function("window.rational !== undefined")
    other.get_by_role("button", name="Notify me").click()
    home.wait_for_selector('a[aria-label="Notifications, 1 unread"]')
    assert errors == []
    context.close()


def test_a_push_message_is_shown_and_its_link_kept(browser, site):
    chromium_only(browser)
    url, _ = site
    context = browser.new_context()
    context.grant_permissions(["notifications"], origin=url)
    page = context.new_page()
    page.goto(url)
    page.wait_for_function("navigator.serviceWorker.controller !== null")
    cdp = context.new_cdp_session(page)
    registrations = []
    cdp.on("ServiceWorker.workerRegistrationUpdated", lambda e: registrations.extend(e["registrations"]))
    cdp.send("ServiceWorker.enable")
    page.wait_for_timeout(200)
    (registration,) = [r for r in registrations if not r["isDeleted"]]
    message = {"title": "Your order shipped", "body": "Friday", "url": "/orders/42", "tag": "n1"}
    cdp.send(
        "ServiceWorker.deliverPushMessage",
        {"origin": url, "registrationId": registration["registrationId"], "data": json.dumps(message)},
    )
    script = (
        "navigator.serviceWorker.ready.then(r => r.getNotifications())"
        ".then(ns => ns.map(n => [n.title, n.body, n.tag, n.data.url]))"
    )
    shown = []
    for _ in range(50):  # the worker shows it a moment after the push arrives
        shown = page.evaluate(script)
        if shown:
            break
        page.wait_for_timeout(100)
    assert shown == [["Your order shipped", "Friday", "n1", url + "/orders/42"]]
    context.close()


def test_the_subscribe_button_sends_the_devices_subscription(browser, site):
    chromium_only(browser)
    url, notifier = site
    context = browser.new_context()
    context.grant_permissions(["notifications"], origin=url)
    context.add_init_script(FAKE_SUBSCRIBE)
    page = context.new_page()
    errors = collect_errors(page)
    page.goto(url + "/devices")
    page.wait_for_function("navigator.serviceWorker.controller !== null")
    page.get_by_role("button", name="Turn on notifications").click()
    page.wait_for_selector("text=Subscribed")
    assert page.evaluate("window.subscribedWith") == 65  # the server's public key, as bytes
    with concurrent.futures.ThreadPoolExecutor() as pool:  # Playwright's own event loop runs in this thread
        stored = pool.submit(asyncio.run, notifier.store.subscriptions("7")).result()
    assert stored == [{"endpoint": FCM, "keys": KEYS}]
    assert errors == []
    context.close()
