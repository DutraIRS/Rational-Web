"""The real Stripe, in its test mode: what we send, what it does, and the webhooks that it signs.

Started by hand (the workflow "Stripe"), because it needs a key. On your own computer, with the ``stripe`` command
(https://docs.stripe.com/stripe-cli) installed::

    RATIONAL_STRIPE_KEY=sk_test_... pytest tests/stripe_api/test_live.py

It makes customers, products and subscriptions in that account and removes them again. Stripe allows no program to
fill in its payment page: by_hand.py is for that part.
"""

import asyncio
import contextlib
import os
import re
import socket
import subprocess
import threading
import time

import httpx
import pytest
import uvicorn

from rational import App, ButtonLink, Main, Page
from rational.stripe import Stripe, StripeError

KEY = os.environ.get("RATIONAL_STRIPE_KEY", "").strip()
VERSION = os.environ.get("RATIONAL_STRIPE_VERSION", "2026-12-16.endive")
pytestmark = [
    pytest.mark.skipif(not KEY, reason="RATIONAL_STRIPE_KEY is not set"),
    pytest.mark.timeout(180),
]
if KEY and not KEY.startswith(("sk_test_", "rk_test_")):
    raise RuntimeError("RATIONAL_STRIPE_KEY is not a key of the test mode: with a live one, this would move real money")


class Shop:
    """An app that takes payments, on a real port, and the events that reached its handler."""

    def __init__(self):
        self.app = App(secret_key="k" * 32)
        self.stripe = Stripe(self.app, secret_key=KEY, base_url="https://shop.example", api_version=VERSION)
        self.events = []
        self.stripe.handler(self.events.append)
        self.params = {}
        shop = self

        @self.app.page("/")
        class Buy(Page):
            def render(self):
                return Main(ButtonLink("Buy", href=shop.stripe.checkout_url(self.context, **shop.params)))

    async def wait(self, kind, about=None, *, after=0, seconds=60):
        """The first event of this type, about this object, that arrived after so many others."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            for event in self.events[after:]:
                if event["type"] == kind and about in (None, event["data"]["object"]["id"]):
                    return event
            await asyncio.sleep(0.2)
        raise AssertionError(f"no {kind} in {seconds} s; there were {[event['type'] for event in self.events[after:]]}")


@contextlib.contextmanager
def serving(app):
    """The app on a real port, for as long as the block runs: its address."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, args=([listener],), daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"  # a connection waits until the server has started
    finally:
        server.should_exit = True
        thread.join(5)


def start_cli(*command):
    """The ``stripe`` command. The key travels in the environment, where other programs do not see it."""
    env = {**os.environ, "STRIPE_API_KEY": KEY}
    return subprocess.Popen(["stripe", *command], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


async def resend(event):
    """Have Stripe deliver an event once more."""
    said, _ = await asyncio.to_thread(start_cli("events", "resend", event["id"]).communicate, timeout=60)
    assert event["id"] in said, "Stripe did not send the event again"


@pytest.fixture(scope="module")
def shop():
    shop = Shop()
    with serving(shop.app) as shop.url:
        yield from listening(shop)


def listening(shop):
    """``shop``, while Stripe's tool passes the account's webhooks on to it."""
    listener = start_cli("listen", "--all-snapshot", "--forward-to", f"{shop.url}/stripe/webhook")
    ready, said = threading.Event(), []

    def read():
        for line in listener.stdout:
            if secret := re.search(r"whsec_\w+", line):  # never printed: it signs events for this account
                shop.stripe.webhook_secret = secret[0]
                ready.set()
            elif not ready.is_set():
                said.append(re.sub(r"'?[sr]k_\w+\S*|acct_\w+|\.{3}\w{4}\b", "(hidden)", line))

    threading.Thread(target=read, daemon=True).start()
    try:
        assert ready.wait(30), f"`stripe listen` did not start. May this key use it? It said: {said[-5:]}"
        yield shop
    finally:
        listener.terminate()
        listener.wait(10)


@pytest.fixture
async def customer(shop):
    made = await shop.stripe.request("POST", "/v1/customers", description="Rational Web test, may be deleted")
    yield made["id"]
    await shop.stripe.request("DELETE", f"/v1/customers/{made['id']}")  # ends its subscriptions too


@pytest.fixture
async def prices(shop):
    """Two monthly prices of one product."""
    product = await shop.stripe.request("POST", "/v1/products", name="Rational Web test plan")
    made = [
        await shop.stripe.request(
            "POST",
            "/v1/prices",
            product=product["id"],
            currency="usd",
            unit_amount=amount,
            recurring={"interval": "month"},
        )
        for amount in (500, 900)
    ]
    yield [price["id"] for price in made]
    await shop.stripe.request("POST", f"/v1/products/{product['id']}", active=False)


def follow_checkout_link(shop, **params):
    """Click "Buy" as a browser would: the id of the session whose page the visitor is sent to."""
    shop.params = {"success_url": "/done?id={CHECKOUT_SESSION_ID}", "cancel_url": "/", **params}
    with httpx.Client(base_url=shop.url) as browser:
        link = re.search(r'href="(/stripe/checkout[^"]+)"', browser.get("/").text)[1].replace("&amp;", "&")
        answer = browser.get(link, headers={"Sec-Fetch-Dest": "document"})
    assert answer.status_code == 303, "Stripe refused the checkout: see the log above"
    location = answer.headers["location"]
    assert location.startswith("https://checkout.stripe.com/")
    assert httpx.get(location).status_code == 200  # Stripe's payment page is there
    return re.search(r"cs_test_\w+", location)[0]


async def test_a_one_time_checkout_and_its_end(shop):
    line = {"quantity": 1, "price_data": {"currency": "usd", "unit_amount": 1500, "product_data": {"name": "Mug"}}}
    session_id = follow_checkout_link(shop, mode="payment", line_items=[line], metadata={"order": 7})
    session = await shop.stripe.request("GET", f"/v1/checkout/sessions/{session_id}")
    assert (session["status"], session["payment_status"], session["amount_total"]) == ("open", "unpaid", 1500)
    assert session["success_url"] == "https://shop.example/done?id={CHECKOUT_SESSION_ID}"

    await shop.stripe.request("POST", f"/v1/checkout/sessions/{session_id}/expire")
    event = await shop.wait("checkout.session.expired", session_id)  # signed by Stripe, and accepted by our route
    assert event["data"]["object"]["metadata"] == {"order": "7"}


async def test_a_subscription_checkout(shop, customer, prices):
    session_id = follow_checkout_link(
        shop, mode="subscription", customer=customer, line_items=[{"price": prices[0], "quantity": 1}]
    )
    session = await shop.stripe.request("GET", f"/v1/checkout/sessions/{session_id}")
    assert (session["mode"], session["customer"]) == ("subscription", customer)


async def test_an_idempotency_key_makes_one_session(shop):
    line = {"quantity": 1, "price_data": {"currency": "usd", "unit_amount": 1500, "product_data": {"name": "Mug"}}}
    order = {"mode": "payment", "success_url": "/done", "idempotency_key": f"order-{time.time_ns()}"}
    first = await shop.stripe.checkout(line_items=[line], **order)
    assert (await shop.stripe.checkout(line_items=[line], **order))["id"] == first["id"]
    with pytest.raises(StripeError) as refused:
        await shop.stripe.checkout(line_items=[{**line, "quantity": 2}], **order)
    assert refused.value.status == 400


def payment(method):
    return {
        "amount": 1500,
        "currency": "usd",
        "payment_method": method,
        "confirm": True,
        "return_url": "https://shop.example/done",
    }


async def test_a_refused_card(shop):
    before = len(shop.events)
    with pytest.raises(StripeError, match="declined") as refused:
        await shop.stripe.request("POST", "/v1/payment_intents", **payment("pm_card_visa_chargeDeclined"))
    assert refused.value.status == 402
    event = await shop.wait("payment_intent.payment_failed", after=before)
    assert event["data"]["object"]["last_payment_error"]["code"] == "card_declined"


async def test_a_card_that_asks_for_confirmation(shop):
    """3-D Secure: not paid yet, and the bank's page is next."""
    intent = await shop.stripe.request("POST", "/v1/payment_intents", **payment("pm_card_threeDSecure2Required"))
    assert intent["status"] == "requires_action"
    assert intent["next_action"]["type"] == "redirect_to_url"
    await shop.wait("payment_intent.requires_action", intent["id"])


async def test_an_event_that_comes_twice(shop):
    """Stripe may send an event again. It is the same event, so a handler that records the id knows it."""
    intent = await shop.stripe.request("POST", "/v1/payment_intents", **payment("pm_card_visa"))
    event = await shop.wait("payment_intent.succeeded", intent["id"])
    before = len(shop.events)
    await resend(event)
    again = await shop.wait("payment_intent.succeeded", intent["id"], after=before)
    assert again["id"] == event["id"]


async def test_a_subscription_from_its_start_to_its_end(shop, customer, prices):
    stripe = shop.stripe
    card = await stripe.request("POST", "/v1/payment_methods/pm_card_visa/attach", customer=customer)
    made = await stripe.request(
        "POST",
        "/v1/subscriptions",
        customer=customer,
        items=[{"price": prices[0]}],
        default_payment_method=card["id"],
    )
    created = await shop.wait("customer.subscription.created", made["id"])
    read = await stripe.subscription(made["id"], expand=["default_payment_method"])
    assert (read["status"], read["default_payment_method"]["card"]["last4"]) == ("active", "4242")

    async def change(**params):
        before = len(shop.events)
        await stripe.request("POST", f"/v1/subscriptions/{made['id']}", **params)
        await shop.wait("customer.subscription.updated", made["id"], after=before)
        return await stripe.subscription(made["id"])

    changed = await change(items=[{"id": read["items"]["data"][0]["id"], "price": prices[1]}])
    assert changed["items"]["data"][0]["price"]["id"] == prices[1]
    assert (await change(cancel_at_period_end=True))["cancel_at_period_end"] is True
    assert (await change(cancel_at_period_end=False))["cancel_at_period_end"] is False

    # An old event that arrives last tells the old state: only reading the subscription tells the present one.
    before = len(shop.events)
    await resend(created)
    late = await shop.wait("customer.subscription.created", made["id"], after=before)
    assert late["data"]["object"]["items"]["data"][0]["price"]["id"] == prices[0]
    assert (await stripe.subscription(made["id"]))["items"]["data"][0]["price"]["id"] == prices[1]

    await stripe.request("DELETE", f"/v1/subscriptions/{made['id']}")
    await shop.wait("customer.subscription.deleted", made["id"])
    assert (await stripe.subscription(made["id"]))["status"] == "canceled"


async def test_the_customer_portal(shop, customer, prices):
    stripe = shop.stripe
    settings = await stripe.request(
        "POST",
        "/v1/billing_portal/configurations",
        features={
            "payment_method_update": {"enabled": True},
            "subscription_cancel": {"enabled": True, "mode": "at_period_end"},
        },
    )
    try:
        everything = await stripe.portal(customer, return_url="/account", configuration=settings["id"])
        assert everything["url"].startswith("https://billing.stripe.com/")
        assert everything["return_url"] == "https://shop.example/account"
        one_thing = {"type": "payment_method_update"}
        card = await stripe.portal(customer, configuration=settings["id"], flow_data=one_thing)
        assert card["flow"]["type"] == "payment_method_update"
    finally:
        with contextlib.suppress(StripeError):  # the account's default one cannot be switched off
            await stripe.request("POST", f"/v1/billing_portal/configurations/{settings['id']}", active=False)
