Taking payments with Stripe
===========================

:class:`~rational.stripe.Stripe` covers Checkout, the customer portal and webhooks, talking to
the REST API directly (``pip install`` nothing extra)::

    from rational.stripe import Stripe

    stripe = Stripe(app, secret_key=STRIPE_SECRET_KEY, webhook_secret=STRIPE_WEBHOOK_SECRET,
                    base_url="https://shop.example")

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

``stripe.checkout_url`` signs the parameters, so nothing is sent to Stripe while the page
renders and the link cannot be altered. Given the page's context it works only in this visitor's
session (required for a link that names a ``customer``), and it expires after an hour
(``Stripe(link_ttl=...)``). Prefetches and requests from other pages' ``<img>`` tags are refused, so
only a click creates a Checkout Session, and one address may do so 60 times a minute
(``Stripe.checkout_rate``). To create one from a ``POST`` instead, call
``await stripe.checkout(...)`` in an event handler and ``raise redirect(session["url"])``.
``stripe.portal(customer_id, return_url=...)`` creates a customer portal session; other keywords go
to the API as given — ``configuration="bpc_123"`` for a portal configuration you made, or
``flow_data={"type": "payment_method_update"}`` to send the visitor straight to one flow.
``stripe.customer(id)`` and ``stripe.subscription(id, expand=[...])`` read a customer and a
subscription (``expand=["default_payment_method"]`` fills in the card on file), and
``await stripe.request(method, path, **params)`` calls any other endpoint of the REST API with the
same parameter encoding and ``StripeError`` when Stripe refuses.
``base_url`` makes site paths (``/done``) absolute everywhere; without it they must be absolute
URLs, except in ``--dev`` (a request's ``Host`` header can be forged, and would choose where Stripe
sends the customer back). Webhook handlers run only after the ``Stripe-Signature`` header is checked
against the raw request body, and calls signed more than five minutes earlier are refused; a call
replayed within those five minutes is not. Without ``webhook_secret`` every webhook call is refused. Point Stripe at ``https://shop.example/stripe/webhook``. Stripe may send
an event more than once: make handlers idempotent (record ``event["id"]``).
