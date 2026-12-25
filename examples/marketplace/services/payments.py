"""Taking the money, on Stripe's own page (Stripe Checkout).

``ShopService.checkout`` places the order and sets its stock aside; the customer then pays at Stripe. Only
Stripe's webhook makes the order "confirmed": the customer coming back proves nothing, since anybody can type the
address they come back to. An order nobody pays in time is cancelled by the webhook too, and its stock returns to
the shop. A job does the same for an order that never got its payment page, which Stripe cannot know about.

Without ``STRIPE_SECRET_KEY`` there is no payment, and orders are confirmed as they are placed.
"""

from datetime import UTC, datetime, timedelta

from rational.jobs import Jobs
from rational.stripe import Stripe

import settings
from .orders import cancel_order, cancel_orders_without_page, confirm_order, page_made
from models import OrderOut

PAY_WITHIN = timedelta(hours=1)  # how long the stock waits; Stripe allows 30 minutes to 24 hours


class Payments:
    """Stripe, once ``connect`` has found its key."""

    stripe: Stripe | None = None

    def connect(self, app) -> None:
        """Adds the ``/stripe/webhook`` route and the clean-up job to the app."""
        if not settings.STRIPE_SECRET_KEY:
            return
        self.database = app.db
        self.jobs = Jobs(app)
        self.stripe = Stripe(
            app,
            secret_key=settings.STRIPE_SECRET_KEY,
            webhook_secret=settings.STRIPE_WEBHOOK_SECRET,
            base_url=settings.SITE_URL,
            api_version="2026-12-16.endive",  # what this code was tested with, whatever the account's default is
        )

        @self.stripe.handler
        async def on_stripe(event):
            """Stripe repeats an event until it is answered, so what these two do, they do once."""
            if not event["type"].startswith("checkout.session."):
                return
            session = event["data"]["object"]
            order_id = (session.get("metadata") or {}).get("order")
            if order_id is None:  # a payment for something else, on the same Stripe account
                return
            match event["type"]:
                case "checkout.session.completed" | "checkout.session.async_payment_succeeded":
                    if session["payment_status"] != "unpaid":  # a bank debit completes the checkout before it pays
                        await confirm_order(app.db, int(order_id))
                case "checkout.session.expired" | "checkout.session.async_payment_failed":
                    await cancel_order(app.db, int(order_id))

        @self.jobs.every(minutes=10)
        async def cancel_lost_orders() -> None:
            await cancel_orders_without_page(app.db, placed_before=datetime.now(UTC) - PAY_WITHIN)

    async def page(self, order: OrderOut) -> str:
        """The address of the Stripe page where ``order`` is paid. Asked again, it is the same page: with the
        idempotency key an order has one, so it cannot be paid twice. Raises ``StripeError``."""
        pay_by = int((order.created_at.replace(tzinfo=UTC) + PAY_WITHIN).timestamp())
        session = await self.stripe.checkout(
            mode="payment",
            line_items=[
                {
                    "quantity": line.quantity,
                    "price_data": {
                        "currency": "usd",
                        "unit_amount": line.price_cents,  # the price on the order, not one the browser sent
                        "product_data": {"name": line.name},
                    },
                }
                for line in order.lines
            ],
            metadata={"order": order.id},  # how the webhook knows what was paid
            expires_at=pay_by,
            success_url=f"/orders?placed={order.id}",
            cancel_url="/orders",
            idempotency_key=f"order-{order.id}-{pay_by}",
        )
        await page_made(self.database, order.id)  # before the customer has the address, and can pay
        return session["url"]


payments = Payments()
