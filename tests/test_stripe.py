"""Stripe Checkout, portal and signed webhooks, against a fake Stripe API."""

import hashlib
import hmac
import json
import time

import anyio
import pytest
from starlette.testclient import TestClient as StarletteClient

from rational import App, ButtonLink, Page, Text, _http
from rational.stripe import Stripe, StripeError, _stripe_form
from rational.testing import TestClient


class FakeStripe:
    """Answers checkout, portal and customer calls, and records what was sent."""

    def __init__(self):
        self.checkouts = []
        self.portals = []
        self.fail = False

    async def __call__(self, method, url, *, form=None, headers=None, auth=None, **kwargs):
        assert auth == ("sk_test_x", ""), "the secret key rides as HTTP Basic"
        if self.fail:
            raise _http.HTTPError(402, json.dumps({"error": {"message": "Your card was declined."}}), url)
        if url.endswith("/v1/checkout/sessions"):
            self.checkouts.append(form)
            return {"id": "cs_test_1", "url": "https://checkout.stripe.com/c/cs_test_1"}
        if url.endswith("/v1/billing_portal/sessions"):
            self.portals.append(form)
            return {"id": "bps_1", "url": "https://billing.stripe.com/p/bps_1"}
        if "/v1/customers/" in url:
            return {"id": url.rsplit("/", 1)[1], "email": "ada@x.example"}
        raise AssertionError(f"unexpected call {method} {url}")


def stripe_app(fake, *, debug=False, **kwargs):
    app = App(secret_key="k" * 40, debug=debug)
    events = []
    stripe = Stripe(app, secret_key="sk_test_x", webhook_secret="whsec_1", **kwargs)

    @stripe.handler
    async def on_event(event):
        events.append(event)

    @app.page("/upgrade")
    class Upgrade(Page):
        def render(self):
            return Text("upgrade")

    client = TestClient(app)
    return app, stripe, client, events


def sign(payload: bytes, secret: str, timestamp: int | None = None) -> str:
    t = int(time.time()) if timestamp is None else timestamp
    mac = hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={t},v1={mac}"


def test_checkout_url_creates_the_session_on_click(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(_http, "request", fake)
    _app, stripe, client, _ = stripe_app(fake, base_url="https://shop.example")
    url = stripe.checkout_url(
        line_items=[{"price": "price_123", "quantity": 2}],
        mode="payment",
        success_url="/done",
        cancel_url="/upgrade",
        customer_email="ada@x.example",
    )
    assert url.startswith("/stripe/checkout?c=")

    answer = client.http.get(url, follow_redirects=False)
    assert answer.status_code == 303
    assert answer.headers["location"] == "https://checkout.stripe.com/c/cs_test_1"
    sent = fake.checkouts[0]
    assert sent["line_items[0][price]"] == "price_123"
    assert sent["line_items[0][quantity]"] == "2"
    assert sent["mode"] == "payment"
    assert sent["customer_email"] == "ada@x.example"
    assert sent["success_url"] == "https://shop.example/done"
    assert sent["cancel_url"].endswith("/upgrade")


def test_checkout_link_cannot_be_forged(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(_http, "request", fake)
    _app, stripe, client, _ = stripe_app(fake, base_url="https://shop.example")
    assert client.http.get("/stripe/checkout?c=forged", follow_redirects=False).status_code == 404
    assert client.http.get("/stripe/checkout", follow_redirects=False).status_code == 404
    url = stripe.checkout_url(mode="payment", success_url="/done", cancel_url="/u")
    first = client.http.get(url, follow_redirects=False)
    again = client.http.get(url, follow_redirects=False)
    assert first.status_code == again.status_code == 303  # a signed link, not a one-time token


def test_webhooks_are_verified_before_the_handler_runs(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(_http, "request", fake)
    _app, _stripe, client, events = stripe_app(fake)
    payload = json.dumps(
        {"id": "evt_1", "type": "checkout.session.completed", "data": {"object": {"id": "cs_1"}}}
    ).encode()

    ok = client.http.post("/stripe/webhook", content=payload, headers={"Stripe-Signature": sign(payload, "whsec_1")})
    assert ok.status_code == 200 and ok.json() == {"received": True}
    assert events[0]["type"] == "checkout.session.completed"

    wrong = client.http.post(
        "/stripe/webhook", content=payload, headers={"Stripe-Signature": sign(payload, "whsec_other")}
    )
    assert wrong.status_code == 400 and events[-1] is events[0]

    stale = sign(payload, "whsec_1", timestamp=int(time.time()) - 3600)
    old = client.http.post("/stripe/webhook", content=payload, headers={"Stripe-Signature": stale})
    assert old.status_code == 400

    body_swap = json.dumps({"id": "evt_2", "type": "charge.refunded"}).encode()
    reused = sign(payload, "whsec_1")
    tampered = client.http.post("/stripe/webhook", content=body_swap, headers={"Stripe-Signature": reused})
    assert tampered.status_code == 400


def test_portal_customer_and_api_errors(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(_http, "request", fake)
    _app, stripe, _client, _ = stripe_app(fake)

    from asyncio import run

    async def calls():
        portal = await stripe.portal("cus_1", return_url="/account")
        assert fake.portals[0] == {"customer": "cus_1", "return_url": "/account"}
        assert portal["url"] == "https://billing.stripe.com/p/bps_1"
        who = await stripe.customer("cus_9")
        assert who["email"] == "ada@x.example"
        fake.fail = True
        try:
            await stripe.checkout(mode="payment")
        except StripeError as e:
            return e
        return None

    error = run(calls())
    assert error is not None and error.status == 402 and "card was declined" in str(error)


def test_nested_parameters_become_stripes_form_encoding():
    form = _stripe_form({"mode": "payment", "metadata": {"order": "7"}, "line_items": [{"price": "p", "quantity": 1}]})
    assert form == {
        "mode": "payment",
        "metadata[order]": "7",
        "line_items[0][price]": "p",
        "line_items[0][quantity]": "1",
    }


def test_webhooks_need_a_secret_and_accept_any_current_signature(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(_http, "request", fake)
    app = App(secret_key="k" * 40)
    unconfigured = Stripe(app, secret_key="sk_test_x", path="/open")
    payload = b'{"type": "checkout.session.completed"}'
    forged = TestClient(app).http.post(
        "/open/webhook", content=payload, headers={"Stripe-Signature": sign(payload, "")}
    )
    assert forged.status_code == 503  # an empty secret would let anyone sign events
    assert unconfigured.handlers == []

    _, _stripe, client, events = stripe_app(fake)
    rolled = sign(payload, "whsec_old") + "," + sign(payload, "whsec_1").split(",")[1]  # two v1 while rolling
    assert client.http.post("/stripe/webhook", content=payload, headers={"Stripe-Signature": rolled}).status_code == 200
    assert events == [json.loads(payload)]


def test_a_failed_checkout_shows_an_error_page(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(_http, "request", fake)
    _, stripe, client, _ = stripe_app(fake)
    fake.fail = True
    link = stripe.checkout_url(line_items=[{"price": "price_1", "quantity": 1}], mode="payment")
    response = client.http.get(link, follow_redirects=False)
    assert response.status_code == 502 and "Checkout is not available" in response.text


def test_a_nan_timestamp_does_not_skip_the_freshness_check(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(_http, "request", fake)
    app = App(secret_key="k" * 40)
    Stripe(app, secret_key="sk_test_x", webhook_secret="whsec_1", path="/stripe")
    payload = b'{"type": "checkout.session.completed"}'
    t = int(time.time())
    mac = hmac.new(b"whsec_1", b"nan." + payload, hashlib.sha256).hexdigest()
    forged_nan = TestClient(app).http.post(
        "/stripe/webhook", content=payload, headers={"Stripe-Signature": "t=nan,v1=" + mac}
    )
    assert forged_nan.status_code == 400  # nan fails the staleness check instead of bypassing it
    mac2 = hmac.new(b"whsec_1", f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    fresh = TestClient(app).http.post(
        "/stripe/webhook", content=payload, headers={"Stripe-Signature": f"t={t},v1={mac2}"}
    )
    assert fresh.status_code == 200


def test_in_dev_site_paths_follow_the_request_once_under_a_prefix(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(_http, "request", fake)
    app, stripe, _client, _events = stripe_app(fake, debug=True)
    link = stripe.checkout_url(line_items=[], mode="payment", success_url="/done", cancel_url="https://x.example/c")
    served = StarletteClient(app, base_url="https://site.example", root_path="/shop")
    assert served.get(link, follow_redirects=False).status_code == 303
    assert fake.checkouts[0]["success_url"] == "https://site.example/shop/done"
    assert fake.checkouts[0]["cancel_url"] == "https://x.example/c"


def test_base_url_makes_site_paths_absolute_everywhere(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(_http, "request", fake)
    _app, stripe, client, _events = stripe_app(fake, base_url="https://shop.example/")

    async def run():
        await stripe.portal("cus_1", return_url="/account")
        await stripe.checkout(mode="payment", success_url="/done")

    anyio.run(run)
    assert fake.portals[0]["return_url"] == "https://shop.example/account"
    assert fake.checkouts[0]["success_url"] == "https://shop.example/done"
    client.http.get(stripe.checkout_url(mode="payment", success_url="/ok"), follow_redirects=False)
    assert fake.checkouts[1]["success_url"] == "https://shop.example/ok"


def test_portal_without_a_return_url_sends_none(monkeypatch):
    sent = []

    async def fake(method, url, *, form=None, **kwargs):
        sent.append(form)
        return {"url": "https://billing.stripe.com/p/1"}

    monkeypatch.setattr(_http, "request", fake)
    stripe = Stripe(App(secret_key="k" * 40), secret_key="sk")
    anyio.run(stripe.portal, "cus_1")
    assert sent == [{"customer": "cus_1"}]


def test_booleans_are_written_the_way_stripe_reads_them():
    assert _stripe_form({"allow_promotion_codes": True, "x": {"y": False}}) == {
        "allow_promotion_codes": "true",
        "x[y]": "false",
    }


def test_customer_ids_cannot_change_the_path(monkeypatch):
    called = []

    async def fake(method, url, **kwargs):
        called.append(url)
        return {}

    monkeypatch.setattr(_http, "request", fake)
    stripe = Stripe(App(secret_key="k" * 40), secret_key="sk")
    anyio.run(stripe.customer, "cus_1/../../v1/charges")
    assert called == ["https://api.stripe.com/v1/customers/cus_1%2F..%2F..%2Fv1%2Fcharges"]


def test_an_answer_without_a_url_shows_the_error_page(monkeypatch):
    async def fake(method, url, **kwargs):
        return {"id": "cs_without_url"}

    monkeypatch.setattr(_http, "request", fake)
    _app, stripe, client, _events = stripe_app(None)
    reply = client.http.get(stripe.checkout_url(mode="payment"), follow_redirects=False)
    assert reply.status_code == 502 and "not available" in reply.text


def test_a_signature_with_non_ascii_characters_is_refused_not_a_crash():
    _app, _stripe, client, events = stripe_app(None)
    payload = b'{"type":"x"}'
    header = f"t={int(time.time())},v1=é".encode()
    reply = client.http.post("/stripe/webhook", content=payload, headers={"Stripe-Signature": header})
    assert reply.status_code == 400 and events == []


def bound_link_app(fake):
    """A page that binds its checkout link to the visitor's session (review 2026-11-24, #3)."""
    app = App(secret_key="k" * 40)
    stripe = Stripe(app, secret_key="sk_test_x", base_url="https://shop.example")

    @app.page("/upgrade")
    class Upgrade(Page):
        def render(self):
            return ButtonLink("Pay", href=stripe.checkout_url(self.context, customer="cus_1", mode="payment"))

    return app, stripe


def test_a_bound_link_works_only_in_the_visitors_session(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(_http, "request", fake)
    app, _ = bound_link_app(fake)
    visitor = TestClient(app)
    page = visitor.open("/upgrade")
    link = next(a.get("href") for a in page.dom.find_all("a") if a.text == "Pay")

    stranger = TestClient(app).http.get(link, follow_redirects=False)
    assert stranger.status_code == 403 and fake.checkouts == []

    mine = visitor.http.get(link, follow_redirects=False)
    assert mine.status_code == 303 and fake.checkouts[0]["customer"] == "cus_1"


def test_links_are_checked_before_calling_stripe(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(_http, "request", fake)
    _app, stripe, client, _ = stripe_app(fake)
    with pytest.raises(TypeError, match="customer"):
        stripe.checkout_url(customer="cus_1", mode="payment")  # would work for anyone holding it
    with pytest.raises(ValueError, match="base_url"):
        stripe.checkout_url(mode="payment", success_url="/done")  # the Host header would decide

    link = stripe.checkout_url(mode="payment", success_url="https://shop.example/done")
    for headers in ({"sec-purpose": "prefetch"}, {"purpose": "prefetch"}):
        assert client.http.get(link, headers=headers, follow_redirects=False).status_code == 503
    for dest in ("image", "empty"):  # an <img>, and the runtime's client-side navigation: no error in the log
        answer = client.http.get(link, headers={"sec-fetch-dest": dest}, follow_redirects=False)
        assert answer.status_code == 204 and "text/html" not in answer.headers.get("content-type", "")
    assert fake.checkouts == []
    page = {"sec-fetch-dest": "document", "sec-fetch-user": "?1"}
    assert client.http.get(link, headers=page, follow_redirects=False).status_code == 303


def test_checkout_links_expire(monkeypatch):
    fake = FakeStripe()
    monkeypatch.setattr(_http, "request", fake)
    _app, stripe, client, _ = stripe_app(fake, link_ttl=60)
    link = stripe.checkout_url(mode="payment")
    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + 61)
    assert client.http.get(link, follow_redirects=False).status_code == 404


async def test_request_calls_any_endpoint_and_encodes_like_the_rest(monkeypatch):
    calls = []

    async def fake(method, url, **kwargs):
        calls.append((method, url, kwargs.get("form")))
        return {}

    monkeypatch.setattr(_http, "request", fake)
    stripe = Stripe(App(), secret_key="sk_test_x")
    await stripe.request("get", "/v1/subscriptions/sub_123", expand=["default_payment_method"])
    await stripe.request("DELETE", "/v1/subscriptions/sub_123")
    await stripe.request("POST", "/v1/invoices", customer="cus_1", metadata={"order": "7"})
    (get, delete, post) = calls
    assert get[0] == "GET" and get[2] is None  # a GET's arguments are query parameters, not a body
    assert "expand%5B0%5D=default_payment_method" in get[1]
    assert delete[0] == "DELETE" and delete[2] is None  # nothing to send: no body at all
    assert post[2] == {"customer": "cus_1", "metadata[order]": "7"}  # nested values encode Stripe's way


async def test_subscription_reads_one_subscription(monkeypatch):
    calls = []

    async def fake(method, url, **kwargs):
        calls.append((method, url))
        return {"id": "sub_9", "status": "active"}

    monkeypatch.setattr(_http, "request", fake)
    stripe = Stripe(App(), secret_key="sk_test_x")
    answer = await stripe.subscription("sub_9", expand=["default_payment_method"])
    assert answer["id"] == "sub_9"
    ((method, url),) = calls
    assert method == "GET"
    assert url.endswith("/v1/subscriptions/sub_9?expand%5B0%5D=default_payment_method")


async def test_portal_takes_the_portals_own_parameters(monkeypatch):
    calls = []

    async def fake(method, url, **kwargs):
        calls.append(kwargs.get("form"))
        return {}

    monkeypatch.setattr(_http, "request", fake)
    stripe = Stripe(App(), secret_key="sk_test_x", base_url="https://shop.example")
    await stripe.portal("cus_1", return_url="/account", configuration="bpc_1")
    assert calls[0]["configuration"] == "bpc_1" and calls[0]["customer"] == "cus_1"
    assert calls[0]["return_url"] == "https://shop.example/account"  # made absolute like checkout's urls


async def test_a_request_stripe_refuses_raises_a_stripe_error(monkeypatch):
    async def fake(method, url, **kwargs):
        raise _http.HTTPError(402, json.dumps({"error": {"message": "Your card was declined."}}), url)

    monkeypatch.setattr(_http, "request", fake)
    stripe = Stripe(App(), secret_key="sk_test_x")
    with pytest.raises(StripeError, match="card was declined"):
        await stripe.request("POST", "/v1/charges", amount=10)


async def test_the_api_version_and_the_idempotency_key_travel_as_headers(monkeypatch):
    sent = []

    async def fake(method, url, *, headers=None, form=None, **kwargs):
        sent.append((headers, form))
        return {"id": "cs_1"}

    monkeypatch.setattr(_http, "request", fake)
    plain = Stripe(App(), secret_key="sk_test_x")
    await plain.customer("cus_1")
    pinned = Stripe(App(), secret_key="sk_test_x", api_version="2026-12-16.endive")
    await pinned.request("POST", "/v1/refunds", payment_intent="pi_1", idempotency_key="refund-7")
    await pinned.checkout(mode="payment", idempotency_key="order-7")
    await pinned.customer("cus_1")
    version = {"Stripe-Version": "2026-12-16.endive"}
    assert sent == [
        ({}, None),  # the account's default version decides
        ({**version, "Idempotency-Key": "refund-7"}, {"payment_intent": "pi_1"}),  # a header, not a parameter
        ({**version, "Idempotency-Key": "order-7"}, {"mode": "payment"}),
        (version, None),
    ]
