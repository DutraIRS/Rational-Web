"""What only a person can check at Stripe: its payment page and its customer portal. About ten minutes.

    stripe listen --all-snapshot --forward-to localhost:8000/stripe/webhook  # prints the whsec_... for the next line
    STRIPE_SECRET_KEY=sk_test_... STRIPE_WEBHOOK_SECRET=whsec_... python tests/stripe_api/by_hand.py

Open http://localhost:8000 and go through the list. Use any later date, and any code, with the card numbers.
"""

import os

from rational import App, Button, ButtonLink, Heading, Main, Page, Row, State, Table, Text, redirect
from rational.stripe import Stripe

app = App(title="Stripe by hand")
stripe = Stripe(
    app,
    secret_key=os.environ["STRIPE_SECRET_KEY"],
    webhook_secret=os.environ["STRIPE_WEBHOOK_SECRET"],
    base_url="http://localhost:8000",
    api_version=os.environ.get("STRIPE_API_VERSION", "2026-12-16.endive"),
)
events: list[dict] = []

STEPS = [
    ("Pay once", "4242 4242 4242 4242", "checkout.session.completed, paid"),
    ("Pay once", "4000 0000 0000 0002", "the page says the card was declined; no checkout.session.completed"),
    ("Pay once", "4000 0027 6000 3184", "the bank's page asks for a confirmation; completed only after it"),
    ("Pay once", "the back arrow", "you are here again; no event"),
    ("Subscribe", "4242 4242 4242 4242", "completed, then customer.subscription.created"),
    ("Portal", "change the plan or the card", "customer.subscription.updated"),
    ("Portal", "cancel, then resume", "updated twice: cancel_at_period_end is true, then false"),
]


@stripe.handler
async def on_stripe(event) -> None:
    events.insert(0, event)


def line(amount: int, **price) -> list[dict]:
    return [{"quantity": 1, "price_data": {"currency": "usd", "unit_amount": amount, **price}}]


@app.page("/")
class Checklist(Page):
    seen = State(0)
    problem = State("")

    async def portal(self) -> None:
        customer = next((c for e in events if (c := e["data"]["object"].get("customer"))), None)
        if customer is None:
            self.problem = "Subscribe first: the portal belongs to a customer."
            return
        raise redirect((await stripe.portal(customer, return_url="/"))["url"])

    def refresh(self) -> None:
        self.seen = len(events)

    def render(self):
        once = line(1500, product_data={"name": "Mug"})
        monthly = line(500, product_data={"name": "Plan"}, recurring={"interval": "month"})
        here = {"success_url": "/", "cancel_url": "/"}
        pay = stripe.checkout_url(self.context, mode="payment", line_items=once, **here)
        subscribe = stripe.checkout_url(self.context, mode="subscription", line_items=monthly, **here)
        return Main(
            Heading("Stripe by hand", level=1),
            Table(["Do", "With", "Expect below"], [list(step) for step in STEPS], caption="Checklist"),
            Row(
                ButtonLink("Pay once", href=pay),
                ButtonLink("Subscribe", href=subscribe),
                Button("Portal", on_click=self.portal),
            ),
            Text(self.problem) if self.problem else None,
            Heading("Events that Stripe signed", level=2),
            Button("Look again", on_click=self.refresh),
            *(Text(describe(event)) for event in events),
        )


def describe(event: dict) -> str:
    thing = event["data"]["object"]
    known = ("id", "status", "payment_status", "cancel_at_period_end")
    return " ".join([event["type"], *(f"{key}={thing[key]}" for key in known if key in thing)])


if __name__ == "__main__":
    app.run()
