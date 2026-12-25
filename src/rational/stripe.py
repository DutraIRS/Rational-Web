"""Stripe: Checkout, the customer portal and signed webhooks, without the SDK.

::

    stripe = Stripe(app, secret_key=STRIPE_SECRET_KEY, webhook_secret=STRIPE_WEBHOOK_SECRET,
                    base_url="https://shop.example")

    @app.page("/upgrade")
    class Upgrade(Page):
        def render(self):
            return ButtonLink("Upgrade", href=stripe.checkout_url(
                self.context,                     # only this visitor's browser can use the link
                line_items=[{"price": "price_123", "quantity": 1}],
                mode="payment",
                success_url="/done",
                cancel_url="/upgrade",
            ))                                    # a signed link; the session is created on click

    @stripe.handler
    async def on_stripe(event):                   # a dict: the parsed, signature-verified event
        if event["type"] == "checkout.session.completed" and event["data"]["object"]["payment_status"] != "unpaid":
            ...                                   # bank debits: checkout.session.async_payment_succeeded, later

``checkout_url`` signs the parameters into a link; clicking it creates the Checkout Session on
Stripe and redirects the browser there, so no API call happens while rendering. Given the page's
context, the link works only in this visitor's browser session; it expires after ``link_ttl``
seconds (an hour) either way. To create the session from a ``POST`` instead, call
:meth:`Stripe.checkout` in an event handler and ``raise redirect(session["url"])``.

Webhook calls are verified against the ``Stripe-Signature`` header (timestamp plus HMAC of the
exact body) before any handler runs, so forged calls and calls older than ``tolerance`` (five
minutes) are rejected. A call replayed within those five minutes is not, and Stripe itself may send
an event more than once: make handlers idempotent (record ``event["id"]``).
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import math
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlencode

from fastapi import Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from . import _http
from .bots import TooManyRequests, parse_rate
from .concurrency import maybe_await
from .messages import Message
from .security import InvalidToken, Signer, same_text

if TYPE_CHECKING:
    from .app import App
    from .context import Context

_API = "https://api.stripe.com"
_URL_PARAMS = ("success_url", "cancel_url", "return_url")
log = logging.getLogger("rational.stripe")


class StripeError(Exception):
    """Stripe answered with an error status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"Stripe answered HTTP {status}: {message}")
        self.status = status
        self.message = message


Handler = Callable[[dict[str, Any]], Any | Awaitable[Any]]


class Stripe:
    """Adds ``{path}/checkout`` and ``{path}/webhook`` routes to ``app``; talks to the REST API.

    ``base_url`` is the site's public address, which site paths given as ``success_url``,
    ``cancel_url`` or ``return_url`` are made absolute with. Without it those must be absolute URLs,
    except in ``--dev``, where a checkout link uses the address of the request. (Not in production:
    anyone can send a request with another ``Host`` header and pass on the Stripe page it leads to.)

    ``api_version`` is the version of Stripe's API to ask for (``"2026-12-16.endive"``), sent with every call.
    Without it the account's default decides which parameters are accepted and what the answers look like, so
    the same code can work on one account and fail on another. The version of webhook events is chosen
    elsewhere: on the webhook endpoint, when it is made.

    ``checkout_rate`` is how often one address may open a checkout link: each time is a call to Stripe.
    """

    checkout_rate = parse_rate("60/minute")

    def __init__(
        self,
        app: App,
        *,
        secret_key: str,
        webhook_secret: str = "",  # needed to accept webhooks: without it every webhook call is refused
        path: str = "/stripe",
        tolerance: float = 300.0,
        api_url: str = _API,
        base_url: str = "",
        link_ttl: float = 60 * 60,
        api_version: str = "",
    ) -> None:
        self.app = app
        self.link_ttl = link_ttl
        self.base_url = base_url.rstrip("/")
        self.secret_key = secret_key
        self.webhook_secret = webhook_secret
        self.tolerance = tolerance
        self.api_url = api_url.rstrip("/")
        self.api_version = api_version
        self.path = "/" + path.strip("/")
        self.handlers: list[Handler] = []
        app.endpoint(f"{self.path}/checkout", methods=["GET"], csrf=False)(self._checkout_route)
        app.endpoint(f"{self.path}/webhook", methods=["POST"], csrf=False)(self._webhook_route)

    async def _checkout_route(self, context: Context) -> Response:
        """The checkout link's landing route, through :meth:`App.endpoint`: the app's context and error
        reporting are in play, and no CSRF check (it is a GET navigation, and the link is signed)."""
        assert context.request is not None, "the checkout route was called without a request"
        return await self._checkout(context.request, context)

    async def _webhook_route(self, context: Context) -> Response:
        """Stripe's webhook calls, through :meth:`App.endpoint`: no CSRF check — the ``Stripe-Signature``
        header is what authenticates them."""
        assert context.request is not None, "the webhook route was called without a request"
        return await self._webhook(context.request)

    @property
    def _signer(self) -> Signer:
        return self.app.signer("rational.stripe.checkout")

    def handler(self, fn: Handler) -> Handler:
        """Register ``fn(event)`` to run for every verified webhook event."""
        self.handlers.append(fn)
        return fn

    def checkout_url(self, context: Context | None = None, /, **params: Any) -> str:
        """A signed ``href``: clicking it creates the Checkout Session and redirects to Stripe.

        Pass the page's ``self.context`` to bind the link to this visitor's session, so that it
        does not work for anyone who finds it in a log or a shared screenshot; a link that names a
        ``customer`` must be bound. Links expire after ``link_ttl`` seconds. ``success_url`` and
        ``cancel_url`` may be site paths with ``Stripe(base_url=...)``; ``{CHECKOUT_SESSION_ID}``
        in ``success_url`` works as in Stripe's API.
        """
        if context is None and "customer" in params:
            raise TypeError(
                "a checkout link that names a customer would work for anyone holding it: "
                "pass the page's context first, stripe.checkout_url(self.context, customer=...)"
            )
        if not self.base_url and not self.app.debug and any(_site_path(params.get(k)) for k in _URL_PARAMS):
            raise ValueError(
                "site paths in a checkout link need Stripe(base_url=...), the site's public address: "
                "a request's Host header can be forged"
            )
        bound = _session_tag(context.session.id) if context is not None else None
        return f"{self.path}/checkout?c={self._signer.sign({'p': params, 's': bound})}"

    async def checkout(self, **params: Any) -> dict[str, Any]:
        """Create a Checkout Session directly (in an event handler, say); returns Stripe's answer.

        With ``idempotency_key="order-7"``, asking again for the same order returns the session it already
        has, not a second one that could be paid too (see :meth:`request`).
        """
        return await self.request("POST", "/v1/checkout/sessions", **self._absolute(params))

    async def portal(self, customer: str, *, return_url: str | None = None, **params: Any) -> dict[str, Any]:
        """Create a customer portal session (manage cards, subscriptions, invoices); returns its ``url``.

        ``return_url`` may be a site path (``Stripe(base_url=...)`` makes it absolute). Any other keyword
        goes to the API as given, nested values encoded Stripe's way: ``configuration="bpc_123"`` uses a
        portal configuration you made through the API, and ``flow_data={"type": "payment_method_update"}``
        sends the visitor straight to updating their payment method.
        """
        return await self.request(
            "POST",
            "/v1/billing_portal/sessions",
            **self._absolute({"customer": customer, "return_url": return_url, **params}),
        )

    async def customer(self, customer_id: str) -> dict[str, Any]:
        """The Stripe customer with this id, as returned by the API."""
        return await self.request("GET", f"/v1/customers/{quote(customer_id, safe='')}")

    async def subscription(self, subscription_id: str, *, expand: Sequence[str] = ()) -> dict[str, Any]:
        """The subscription with this id, as returned by the API.

        ``expand=["default_payment_method"]`` asks Stripe to fill the answer with the payment method's
        details, so an account page can say which card is on file and when the next payment is due.
        """
        return await self.request("GET", f"/v1/subscriptions/{quote(subscription_id, safe='')}", expand=list(expand))

    async def request(
        self, method: str, path: str, *, idempotency_key: str | None = None, **params: Any
    ) -> dict[str, Any]:
        """Any call to the Stripe REST API, with the same encoding and errors as the methods above.

        ``method`` is ``"GET"``, ``"POST"``, ``"DELETE"``, upper or lower case; ``path`` is the endpoint
        after ``https://api.stripe.com`` (``"/v1/subscriptions/sub_123"``), quoted as needed. ``params``
        are the arguments, encoded as Stripe's form (nested dicts and lists become ``a[b][0]=v``): a
        ``GET`` carries them in the query string, the others in the body. The answer is Stripe's JSON
        object; ``StripeError`` is raised when it answers with an error status::

            await stripe.request("DELETE", "/v1/subscriptions/sub_123")
            await stripe.request("GET", "/v1/invoices", customer="cus_123", limit=10)

        When an answer is lost (a timeout, a restart), you cannot know whether Stripe did what you asked.
        Give a call that moves money an ``idempotency_key`` of its own, the same each time you send it, and
        Stripe does it once, whatever happens: a repeat within 24 hours gets the first answer again. The
        parameters must be the same too::

            await stripe.request("POST", "/v1/refunds", payment_intent=paid, idempotency_key="refund-order-7")
        """
        form = _stripe_form(params) or None
        method = method.upper()
        if method == "GET" and form:  # a GET's arguments are query parameters, not a body
            path = f"{path}?{urlencode(form)}"
            form = None
        return dict(await self._call(method, path, form=form, idempotency_key=idempotency_key))

    def _absolute(self, params: dict[str, Any], origin: str = "") -> dict[str, Any]:
        """``params`` with site paths made absolute: Stripe redirects to them from its own site."""
        origin = self.base_url or origin
        return {
            key: origin + value if key in _URL_PARAMS and origin and str(value).startswith("/") else value
            for key, value in params.items()
        }

    async def _checkout(self, request: Request, context: Context) -> Response:
        from .pages import error_page

        if _prefetch(request):  # not someone who clicked; an error makes the browser ask again when they do
            return Response(status_code=503, headers={"Cache-Control": "no-store"})
        if request.headers.get("sec-fetch-dest", "document") != "document":
            # An <img> on another site, or the runtime's client-side navigation, which loads a link that does
            # not answer with a page the normal way. Nothing went wrong, so it is not an error in the log.
            return Response(status_code=204, headers={"Cache-Control": "no-store"})
        try:
            signed = self._signer.unsign(str(request.query_params.get("c", "")), max_age=self.link_ttl)
            params, bound = dict(signed["p"]), signed["s"]
        except (InvalidToken, TypeError, ValueError, KeyError):
            return await error_page(self.app, request, 404, Message("rw.checkout.invalid"))
        if bound is not None:
            visitor = context.peek_session()
            if visitor is None or not same_text(_session_tag(visitor.id), str(bound)):
                return await error_page(self.app, request, 403, Message("rw.checkout.other_visitor"))
        origin = str(request.base_url).rstrip("/") if self.app.debug else ""
        try:
            await self.app.limiter.hit("rational.stripe.checkout", self.checkout_rate, context)
            session = await self.checkout(**self._absolute(params, origin))
            return RedirectResponse(str(session["url"]), status_code=303)
        except TooManyRequests as e:
            return await error_page(self.app, request, e.status, e.message)
        except (StripeError, KeyError, TypeError, ValueError):
            log.exception("could not create a Stripe Checkout Session")
            return await error_page(self.app, request, 502, Message("rw.checkout.unavailable"))

    async def _webhook(self, request: Request) -> Response:
        payload = await request.body()
        if not self.webhook_secret:  # without a secret anyone could sign events: accept none
            log.error("a Stripe webhook arrived, but Stripe(webhook_secret=...) is not set")
            return JSONResponse({"error": "webhooks are not configured"}, status_code=503)
        try:
            event = self.verify(payload, request.headers.get("Stripe-Signature", ""))
        except ValueError:
            return JSONResponse({"error": "invalid signature"}, status_code=400)
        for fn in self.handlers:
            await maybe_await(fn(event))
        return JSONResponse({"received": True})

    def verify(self, payload: bytes, header: str) -> dict[str, Any]:
        """Check the ``Stripe-Signature`` header against the exact body; return the parsed event.

        Raises ``ValueError`` when the header is malformed, the timestamp is older than
        ``tolerance`` seconds, or the HMAC does not match — the request is then rejected.
        """
        if not self.webhook_secret:
            raise ValueError("no webhook secret is set")
        timestamp, signatures = "", []
        for entry in header.split(","):
            key, _, value = entry.partition("=")
            if key.strip() == "t":
                timestamp = value
            elif key.strip() == "v1":  # several while the endpoint's secret is being rolled
                signatures.append(value)
        try:
            age = abs(time.time() - float(timestamp))
        except ValueError:
            raise ValueError("malformed Stripe signature header") from None
        if not math.isfinite(age) or not signatures or age > self.tolerance:
            raise ValueError("the Stripe signature is stale or missing")
        signed = f"{timestamp}.".encode() + payload
        expected = hmac.new(self.webhook_secret.encode(), signed, hashlib.sha256).hexdigest()
        if not any(same_text(expected, signature) for signature in signatures):
            raise ValueError("the Stripe signature does not match this payload")
        event: dict[str, Any] = json.loads(payload)
        return event

    async def _call(
        self, method: str, endpoint: str, *, form: dict[str, Any] | None = None, idempotency_key: str | None = None
    ) -> Any:
        headers = {"Stripe-Version": self.api_version, "Idempotency-Key": idempotency_key}
        try:
            return await _http.request(
                method,
                f"{self.api_url}{endpoint}",
                form={k: v for k, v in form.items() if v is not None} if form is not None else None,
                headers={name: value for name, value in headers.items() if value},
                auth=(self.secret_key, ""),
            )
        except _http.HTTPError as e:
            message = e.body
            with contextlib.suppress(ValueError, KeyError, TypeError):
                message = json.loads(e.body)["error"]["message"]
            raise StripeError(e.status, str(message)) from e


def _site_path(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("/")


def _session_tag(session_id: str) -> str:
    """What a bound link carries: signed values can be read, so not the session id itself."""
    return hashlib.sha256(f"rational.stripe:{session_id}".encode()).hexdigest()[:32]


def _prefetch(request: Request) -> bool:
    """A request the browser made ahead of a click: a prefetch or a prerender."""
    purpose = (request.headers.get("sec-purpose", "") + request.headers.get("purpose", "")).lower()
    return "prefetch" in purpose or "prerender" in purpose


def _stripe_form(params: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Flatten nested values into Stripe's ``a[b][c]=v`` form encoding."""
    form: dict[str, str] = {}
    for key, value in params.items():
        name = f"{prefix}[{key}]" if prefix else str(key)
        if isinstance(value, dict):
            form.update(_stripe_form(value, name))
        elif isinstance(value, (list, tuple)):
            for i, item in enumerate(value):
                form.update(_stripe_form({str(i): item}, name))
        elif isinstance(value, bool):
            form[name] = "true" if value else "false"
        elif value is not None:
            form[name] = str(value)
    return form
