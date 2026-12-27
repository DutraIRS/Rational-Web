Taking payments with Stripe
===========================

:class:`~rational.stripe.Stripe` covers Checkout, the customer portal and webhooks, talking to
the REST API directly (``pip install`` nothing extra)::

    from rational.stripe import Stripe

    stripe = Stripe(app, secret_key=STRIPE_SECRET_KEY, webhook_secret=STRIPE_WEBHOOK_SECRET,
                    base_url="https://shop.example", api_version="2026-12-16.endive")

    ButtonLink("Upgrade", href=stripe.checkout_url(     # a signed link; Stripe is called on click
        self.context,                                    # only this visitor's browser can use it
        line_items=[{"price": "price_123", "quantity": 1}],
        mode="payment",                                  # or "subscription"
        success_url="/done?session_id={CHECKOUT_SESSION_ID}",
        cancel_url="/upgrade",
    ))

    @stripe.handler
    async def on_stripe(event):                          # only verified events reach here
        if event["type"] in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
            order = event["data"]["object"]
            if order["payment_status"] != "unpaid":      # a bank debit completes the checkout before it pays
                ...

``stripe.checkout_url`` signs the parameters, so nothing is sent to Stripe while the page renders and the link cannot
be altered. Given the page's context it works only in this visitor's session (required for a link that names a
``customer``), and it expires after an hour (``Stripe(link_ttl=...)``). Prefetches and requests from other pages'
``<img>`` tags are refused, so only a click creates a Checkout Session, and one address may do so 60 times a minute
(``Stripe.checkout_rate``). To create one from a ``POST`` instead, call ``await stripe.checkout(...)`` in an event
handler and ``raise redirect(session["url"])``. ``stripe.portal(customer_id, return_url=...)`` creates a customer
portal session; other keywords go to the API as given — ``configuration="bpc_123"`` for a portal configuration you
made, or ``flow_data={"type": "payment_method_update"}`` to send the visitor straight to one flow.
``stripe.customer(id)`` and ``stripe.subscription(id, expand=[...])`` read a customer and a subscription
(``expand=["default_payment_method"]`` fills in the card on file), and ``await stripe.request(method, path,
**params)`` calls any other endpoint of the REST API with the same parameter encoding and ``StripeError`` when Stripe
refuses. ``base_url`` makes site paths (``/done``) absolute everywhere; without it they must be absolute URLs, except
for ``checkout_url`` links in ``--dev`` (a request's ``Host`` header can be forged, and would choose where Stripe
sends the customer back). Webhook handlers run only after the ``Stripe-Signature`` header is checked against the raw
request body, and calls signed more than five minutes earlier are refused; a call replayed within those five minutes
is not. Without ``webhook_secret`` every webhook call is refused. Point Stripe at
``https://shop.example/stripe/webhook``. Stripe may send an event more than once: make handlers idempotent (record
``event["id"]``).

Events can also arrive in another order than things happened, or late: one that says "the plan is Basic" can come after the
one that says "Pro". Do not store what a subscription's event says. Take its id, and ask for how things are now::

    if event["type"].startswith("customer.subscription."):
        current = await stripe.subscription(event["data"]["object"]["id"])
        ...                                              # save current["status"], and the price of its items

The marketplace example is a complete shop that does this, stock included (:doc:`../examples/marketplace`).

The version of Stripe's API
---------------------------

Stripe changes its API in dated versions, and each account has a default one. A new version can refuse what an
older one took: ``payment_method_types=["card"]`` creates a checkout in ``2025-03-31.basil`` and is an error in
``2026-12-16.endive``, which calls it ``allowed_payment_method_types``. Set ``api_version`` to the version you
tested with, and your code keeps working when the account's default changes, or on another account.

Webhook events are not answers to your calls, so ``api_version`` does not reach them: they come in the version of
the webhook endpoint, chosen when you create it at Stripe. Choose the same one.

A call that must not happen twice
---------------------------------

When the answer to a call is lost (a timeout, a restart), you cannot know whether Stripe did what you asked. Give a
call that moves money an ``idempotency_key``, and send it again with the same one::

    await stripe.request("POST", "/v1/refunds", payment_intent=paid, idempotency_key=f"refund-order-{order.id}")

Stripe does it once, and answers a repeat with the first answer for at least 24 hours, errors included. The other
parameters must be the same too. ``stripe.checkout(..., idempotency_key=...)`` gives an order one payment page
however often you ask for it within 24 hours. After that, check that the order is not paid before you ask again.

Trying it on your machine
-------------------------

Use the keys of Stripe's test mode (``sk_test_...``), and the card number ``4242 4242 4242 4242`` with any later date
and any code. Stripe cannot reach your machine, so let its command-line tool pass the webhooks on::

    $ stripe listen --all-snapshot --forward-to localhost:8000/stripe/webhook

It prints the ``whsec_...`` secret to use as ``webhook_secret`` meanwhile. ``stripe listen`` needs a key that may
use it: a restricted key without that permission is refused.

``tests/stripe_api/by_hand.py`` in the repository is a small app with a list of what to try: a payment, a refused card, one that
asks for a confirmation, a subscription and the portal. It shows each event as it arrives.

The customer often returns before the webhook arrives. Do not take ``success_url`` as proof of payment, since anybody
can open it: say that the payment is being confirmed, and look again.

How this module is tested
-------------------------

* On every change, each kind of call goes to ``stripe-mock``, Stripe's own server that knows the parameters of the newest
  version of its API.
* The workflow *Stripe* uses the real Stripe in its test mode, and is started by hand. It creates checkouts, has a card
  refused and one ask for 3-D Secure, starts, changes, cancels and resumes a subscription, opens the portal, and lets
  Stripe sign the webhooks, repeat them and send them late.
* Stripe allows no program to fill in its payment page or to use its portal. ``by_hand.py`` is the list for that.
