"""Our requests against ``stripe-mock``: Stripe's own server that knows the parameters of every call of the newest API.

It needs no key and keeps nothing, so it says that a call is written the way Stripe reads it, not what Stripe does.
CI runs it. For that second part, see test_live.py::

    docker run --rm -p 12111:12111 stripe/stripe-mock
    RATIONAL_STRIPE_MOCK=http://127.0.0.1:12111 pytest tests/stripe_api/test_requests.py
"""

import os
import time

import pytest

from rational import App
from rational.stripe import Stripe, StripeError
from rational.testing import TestClient

MOCK = os.environ.get("RATIONAL_STRIPE_MOCK", "")
pytestmark = pytest.mark.skipif(not MOCK, reason="RATIONAL_STRIPE_MOCK is not set")


@pytest.fixture
def stripe():
    app = App(secret_key="k" * 32)
    return Stripe(app, secret_key="sk_test_123", api_url=MOCK, base_url="https://shop.example")


LINE = {
    "quantity": 2,
    "price_data": {"currency": "usd", "unit_amount": 1500, "product_data": {"name": "Mug", "images": []}},
}


@pytest.mark.parametrize("wrong", [{"line_item": [LINE]}, {"payment_method_types": ["card"]}])
async def test_a_wrong_parameter_is_refused(stripe, wrong):
    """Or the other tests would prove nothing. The second one was right until Stripe renamed it (docs/batteries)."""
    with pytest.raises(StripeError) as refused:
        await stripe.checkout(mode="payment", success_url="/done", **wrong)
    assert refused.value.status == 400


@pytest.mark.parametrize(
    "params",
    [
        {"mode": "payment", "line_items": [LINE], "metadata": {"order": 7}, "expires_at": int(time.time()) + 3600},
        {"mode": "subscription", "line_items": [{"price": "price_123", "quantity": 1}], "customer": "cus_123"},
        {"mode": "subscription", "line_items": [{"price": "price_123"}], "subscription_data": {"trial_period_days": 7}},
        {"mode": "payment", "line_items": [LINE], "allow_promotion_codes": True, "cancel_url": None},
        {"mode": "payment", "line_items": [LINE], "allowed_payment_method_types": ["card"]},
    ],
)
async def test_checkout(stripe, params):
    session = await stripe.checkout(success_url="/done?id={CHECKOUT_SESSION_ID}", idempotency_key="order-7", **params)
    assert session["object"] == "checkout.session"


def test_a_checkout_link(stripe):
    link = stripe.checkout_url(mode="payment", line_items=[LINE], success_url="/done", cancel_url="/")
    # Its answer is an example without a page to go to, so the visitor sees that; a refused call would do the same.
    answer = TestClient(stripe.app).http.get(link, follow_redirects=False)
    assert answer.status_code in (303, 502)


@pytest.mark.parametrize(
    "params",
    [
        {"return_url": "/account"},
        {"configuration": "bpc_123", "return_url": "/account", "locale": "de"},
        {"flow_data": {"type": "payment_method_update"}},
        {"flow_data": {"type": "subscription_cancel", "subscription_cancel": {"subscription": "sub_123"}}},
        {
            "flow_data": {
                "type": "subscription_update_confirm",
                "subscription_update_confirm": {
                    "subscription": "sub_123",
                    "items": [{"id": "si_123", "price": "price_456", "quantity": 1}],
                },
                "after_completion": {"type": "redirect", "redirect": {"return_url": "https://shop.example/account"}},
            }
        },
    ],
)
async def test_portal(stripe, params):
    assert (await stripe.portal("cus_123", **params))["object"] == "billing_portal.session"


async def test_reading_a_customer_and_a_subscription(stripe):
    assert (await stripe.customer("cus_123"))["object"] == "customer"
    subscription = await stripe.subscription("sub_123", expand=["default_payment_method", "latest_invoice.payments"])
    assert subscription["object"] == "subscription"


@pytest.mark.parametrize(
    ("method", "path", "params", "kind"),
    [
        ("POST", "/v1/refunds", {"payment_intent": "pi_123", "idempotency_key": "refund-7"}, "refund"),
        ("POST", "/v1/subscriptions/sub_123", {"cancel_at_period_end": True}, "subscription"),
        ("DELETE", "/v1/subscriptions/sub_123", {}, "subscription"),
        ("GET", "/v1/invoices", {"customer": "cus_123", "limit": 10, "created": {"gte": 1767225600}}, "list"),
    ],
)
async def test_any_other_call(stripe, method, path, params, kind):
    assert (await stripe.request(method, path, **params))["object"] == kind
