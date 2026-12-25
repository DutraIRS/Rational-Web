import hashlib
import hmac
import json
import time

import pytest
from sqlalchemy import text

from rational import _http
from rational.testing import EventFailedError, TestClient


@pytest.fixture
def market(example):
    return example("marketplace")


def cart_count(page) -> str:
    return page.dom.find_all("a", href="/cart")[0].get("aria-label")


def test_search_filter_and_sort(market):
    with TestClient(market.app) as client:
        shop = client.open("/")
        assert "12 products" in shop.text
        shop.input("Search", "key")
        assert "1 product" in shop.text and "Mechanical keyboard" in shop.text
        shop.input("Search", "")
        shop.input("Category", "Books", event="change")
        assert "3 products" in shop.text and "Python in Practice" in shop.text
        shop.input("Sort by", "price-desc", event="change")
        titles = [h.text for h in shop.dom.find_all("h3")]
        assert titles[0] == "Designing Data Systems"
        shop.input("Category", "Not a category", event="change")  # ignored, back to everything
        assert "12 products" in shop.text


def test_cart_updates_everywhere_and_survives_sign_in(market):
    with TestClient(market.app) as client:
        shop = client.open("/")
        assert cart_count(shop) == "Cart, 0 items"
        shop.click("Add Monstera plant to cart")
        assert cart_count(shop) == "Cart, 1 item"  # the header re-rendered by itself
        sold_out = [b for b in shop.dom.find_all("button") if b.get("aria-label") == "Add The Web, Rationally to cart"]
        assert "disabled" in sold_out[0].attrs

        other_tab = client.open("/products/1")
        other_tab.input("Quantity", "2", event="change")
        other_tab.click("Add to cart")
        assert cart_count(other_tab) == "Cart, 3 items"
        shop.input("Search", "plant")  # the first tab catches up on its next interaction
        assert cart_count(shop) == "Cart, 3 items"

        cart = client.open("/cart")
        assert "Pour-over coffee kit" in cart.text and "Monstera plant" in cart.text and "$97.00" in cart.text
        assert "Sign in to check out" in cart.text
        client.open("/login?next=/cart").submit({"name": "ada"})
        cart = client.open("/cart")
        assert "Place order" in cart.text and "$97.00" in cart.text  # the cart is still there


def test_checkout_is_transactional(market):
    with TestClient(market.app) as client:
        client.open("/login").submit({"name": "ada"})
        product = client.open("/products/11")  # the two-person tent: 2 in stock
        product.input("Quantity", "2", event="change")
        product.click("Add to cart")
        cart = client.open("/cart")
        data = cart.submit({"address": "short"})
        assert data["error"]["details"][0]["field"] == "address"
        data = cart.submit({"address": "1 Infinite Loop, Cupertino"})
        assert data["actions"][0]["url"].startswith("/orders?placed=")

        orders = client.open(data["actions"][0]["url"])
        assert "Thank you!" in orders.text and "2 × Two-person tent" in orders.text and "$498.00" in orders.text
        assert "Sold out" in client.open("/products/11").text
        assert "Your cart is empty" in client.open("/cart").text


def test_two_customers_cannot_oversell(market):
    with TestClient(market.app) as ada, TestClient(market.app) as bob:
        carts = []
        for client, name in ((ada, "ada"), (bob, "bob")):
            client.open("/login").submit({"name": name})
            product = client.open("/products/11")
            product.input("Quantity", "2", event="change")
            product.click("Add to cart")
            carts.append(client.open("/cart"))
        ada_cart, bob_cart = carts
        assert ada_cart.submit({"address": "12 Analytical Street"})["actions"]
        data = bob_cart.submit({"address": "34 Compiler Avenue"})
        assert "actions" not in data or not data["actions"]
        assert "Only 0 left of “Two-person tent”" in bob_cart.text
        assert bob.http.get("/api/shop/my-orders").json() == []


def test_api(market):
    with TestClient(market.app) as client:
        books = client.http.get("/api/shop/products", params={"category": "Books", "sort": "price-asc"}).json()
        assert [b["name"] for b in books] == ["The Web, Rationally", "Python in Practice", "Designing Data Systems"]
        assert client.http.get("/api/shop/products", params={"sort": "random"}).status_code == 422
        assert client.http.get("/api/shop/product", params={"product_id": 999}).status_code == 404
        assert client.open("/products/999").status_code == 404
        assert client.http.get("/api/shop/my-orders").status_code == 401


# -- payments: a stand-in for Stripe's API, and events signed as Stripe signs them ------------------------


@pytest.fixture
def paid_market(example, monkeypatch):
    """The shop with Stripe's keys set. ``sessions`` holds what it asked Stripe for, by idempotency key."""
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_x")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_x")
    market = example("marketplace")
    market.sessions = {}
    market.stripe_is_down = False

    async def fake(method, url, *, form=None, headers=None, **kwargs):
        assert url == "https://api.stripe.com/v1/checkout/sessions"
        if market.stripe_is_down:
            raise _http.HTTPError(0, "timed out", url)
        sent = market.sessions.setdefault(headers["Idempotency-Key"], form)
        assert sent == form, "Stripe refuses a key that comes back with other parameters"
        return {"id": "cs_1", "url": f"https://checkout.stripe.com/c/{headers['Idempotency-Key']}"}

    monkeypatch.setattr(_http, "request", fake)
    return market


def buy_tents(client, name="ada", quantity=2):
    client.open("/login").submit({"name": name})
    product = client.open("/products/11")  # the two-person tent: 2 in stock
    product.input("Quantity", str(quantity), event="change")
    product.click("Add to cart")
    return client.open("/cart").submit({"address": "12 Analytical Street"})


def stripe_says(client, kind, *, paid="paid", secret="whsec_x", **metadata):
    event = {"id": "evt_1", "type": kind, "data": {"object": {"payment_status": paid, "metadata": metadata}}}
    body = json.dumps(event).encode()
    now = str(int(time.time()))
    signature = hmac.new(secret.encode(), f"{now}.".encode() + body, hashlib.sha256).hexdigest()
    return client.http.post("/stripe/webhook", content=body, headers={"Stripe-Signature": f"t={now},v1={signature}"})


def order(client):
    (order,) = client.http.get("/api/shop/my-orders").json()
    return order


def stock(client):
    return client.http.get("/api/shop/product", params={"product_id": 11}).json()["stock"]


def test_an_order_is_confirmed_by_stripes_webhook_and_not_by_coming_back(paid_market):
    with TestClient(paid_market.app) as client:
        data = buy_tents(client)
        (sent,) = paid_market.sessions.values()
        assert data["actions"][0]["url"].startswith("https://checkout.stripe.com/c/order-1-")
        assert sent["line_items[0][price_data][unit_amount]"] == "24900" and sent["line_items[0][quantity]"] == "2"
        assert sent["metadata[order]"] == "1" and sent["success_url"] == "http://127.0.0.1:8000/orders?placed=1"
        assert "Your cart is empty" in client.open("/cart").text and stock(client) == 0  # set aside

        assert "waiting for your payment" in client.open("/orders?placed=1").text  # an address anybody can type
        assert stripe_says(client, "checkout.session.completed", secret="whsec_forged", order="1").status_code == 400
        stripe_says(client, "checkout.session.completed", paid="unpaid", order="1")  # a bank debit: not paid yet
        assert order(client)["status"] == "pending"

        for _ in range(2):  # Stripe may say it twice
            assert stripe_says(client, "checkout.session.completed", order="1").status_code == 200
        assert order(client)["status"] == "confirmed"
        assert "Your order is confirmed" in client.open("/orders?placed=1").text
        stripe_says(client, "checkout.session.expired", order="1")  # late, and out of order
        assert order(client)["status"] == "confirmed" and stock(client) == 0


@pytest.mark.parametrize("kind", ["checkout.session.expired", "checkout.session.async_payment_failed"])
def test_an_order_that_is_not_paid_gives_its_stock_back_once(paid_market, kind):
    with TestClient(paid_market.app) as client:
        buy_tents(client)
        for _ in range(2):
            stripe_says(client, kind, order="1")
        assert order(client)["status"] == "cancelled" and stock(client) == 2
        orders = client.open("/orders")
        assert "cancelled" in orders.text and "Pay now" not in orders.text


def test_an_unpaid_order_can_be_paid_later_on_the_same_page(paid_market):
    with TestClient(paid_market.app) as client:
        first = buy_tents(client)["actions"][0]["url"]
        assert client.open("/orders").click("Pay now")["actions"][0]["url"] == first
        assert len(paid_market.sessions) == 1  # one page for the order: it cannot be paid twice

        paid_market.stripe_is_down = True
        orders = client.open("/orders")
        orders.click("Pay now")
        assert "You have not been charged" in orders.text
        assert order(client)["status"] == "pending"  # the first page may be open in another tab: it still counts


def test_when_stripe_is_down_nothing_is_ordered_and_the_cart_stays(paid_market):
    paid_market.stripe_is_down = True
    with TestClient(paid_market.app) as client:
        assert not buy_tents(client).get("actions")
        assert "Two-person tent" in client.open("/cart").text
        assert order(client)["status"] == "cancelled" and stock(client) == 2


def an_hour_later(client, market):
    """The order is over an hour old, and the shop's clean-up job runs."""
    ((job, _),) = market.payments.jobs._schedules

    async def run():
        async with market.app.db.transaction() as db:
            await db.execute(text("UPDATE orders SET created_at = '2026-01-01 00:00:00.000000'"))
        await job.fn()

    client.http.portal.call(run)


def test_an_order_cut_off_before_its_payment_page_gives_its_stock_back(paid_market, monkeypatch):
    async def stop(order):
        raise SystemError("the server stops here")

    with TestClient(paid_market.app) as client:
        client.http.portal.call(paid_market.payments.jobs._schedules[0][0].fn)  # no orders: nothing to do
        with monkeypatch.context() as patch:
            patch.setattr(paid_market.payments, "page", stop)
            with pytest.raises(EventFailedError):
                buy_tents(client)
        client.http.portal.call(paid_market.payments.jobs._schedules[0][0].fn)
        assert order(client)["status"] == "pending" and stock(client) == 0  # a new order may still get its page
        for _ in range(2):
            an_hour_later(client, paid_market)
            assert order(client)["status"] == "cancelled" and stock(client) == 2


def test_an_order_with_a_payment_page_waits_for_the_webhook_however_late_it_is(paid_market):
    with TestClient(paid_market.app) as client:
        buy_tents(client)
        an_hour_later(client, paid_market)
        assert order(client)["status"] == "pending" and stock(client) == 0  # it may be paid
        stripe_says(client, "checkout.session.completed", order="1")
        an_hour_later(client, paid_market)
        assert order(client)["status"] == "confirmed" and stock(client) == 0


def test_only_the_customer_can_pay_an_order_and_other_payments_are_ignored(paid_market):
    with TestClient(paid_market.app) as ada, TestClient(paid_market.app) as bob:
        buy_tents(ada)
        bob.open("/login").submit({"name": "bob"})
        headers = {"X-RW-CSRF": bob.open("/orders").manifest["csrf"]}
        refused = bob.http.post("/api/shop/payment-page", json={"order_id": 1}, headers=headers)
        assert refused.status_code == 404 and "No such order to pay" in refused.text
        assert stripe_says(ada, "checkout.session.completed").status_code == 200  # no order in it: not ours
        assert stripe_says(ada, "invoice.paid", order="1").status_code == 200
        assert order(ada)["status"] == "pending"
