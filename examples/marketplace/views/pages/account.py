"""Signing in and order history."""

import asyncio

from rational import (
    Badge,
    Button,
    Card,
    Column,
    Form,
    Heading,
    Input,
    Page,
    RemoteError,
    Router,
    Row,
    Spacer,
    State,
    Style,
    Text,
    h,
    local_path,
    redirect,
)

from models import OrderOut, SignInForm, price
from services import ShopService
from views.components import Shell
from views.styles import FLAT_CARD, NARROW_CARD, SUCCESS_CARD

router = Router()

STATUS_BADGES = {
    "pending": Badge("waiting for payment", tone="warning"),
    "confirmed": Badge("confirmed", tone="success"),
    "cancelled": Badge("cancelled", tone="neutral"),
}


@router.page("/login")
class Login(Page):
    title = "Sign in · Rational Market"
    next_url = State("/")

    def mount(self):
        self.next_url = local_path(self.request.query_params.get("next"))  # never another site

    def sign_in(self, form: SignInForm):
        # login() rotates the session *id* (against session fixation) but keeps its data: the cart stays.
        self.context.session.login(form.name.strip())
        self.navigate(self.next_url)

    def render(self):
        return Shell(
            Card(
                Heading("Sign in", level=1),
                Text("Demo sign-in: any name works.", muted=True),
                Form(
                    Input("Your name", name="name", required=True, autocomplete="name"),
                    Button("Continue", type="submit", full_width=True),
                    on_submit=self.sign_in,
                ),
                style=NARROW_CARD,
            )
        )


@router.page("/orders", auth="required")
class Orders(Page):
    title = "Your orders · Rational Market"
    orders = State(factory=list)
    placed = State(0)
    problem = State("")

    async def mount(self):
        placed = self.request.query_params.get("placed", "")
        self.placed = int(placed) if placed.isdigit() else 0
        self.orders = await self.use(ShopService).my_orders()
        if self.placed_status() == "pending":
            self.run_task(self.wait_for_payment)

    def placed_status(self) -> str:
        return next((order.status for order in self.orders if order.id == self.placed), "")

    async def wait_for_payment(self):
        """The customer is often back before Stripe's webhook has arrived: look again, for a minute."""
        for _ in range(30):
            await asyncio.sleep(2)
            self.orders = await self.use(ShopService).my_orders()  # a State: the open page updates itself
            if self.placed_status() != "pending":
                return

    def pay(self, order: OrderOut):
        async def go():
            try:
                url = await self.use(ShopService).payment_page(order.id)
            except RemoteError as error:
                self.problem = error.message
                return
            raise redirect(url)

        return go

    def banner(self):
        status = self.placed_status()
        if status == "confirmed":
            return Card(Text("Thank you! Your order is confirmed.", weight=600), role="status", style=SUCCESS_CARD)
        if status == "pending":
            return Card(Text("Thank you! We are waiting for your payment to be confirmed.", weight=600), role="status")
        return None

    def render(self):
        cards = [
            Card(
                Row(
                    Heading(f"Order #{order.id}", level=3),
                    STATUS_BADGES[order.status],
                    Spacer(),
                    Text(f"{order.created_at:%b %d, %Y}", muted=True, size="sm"),
                ),
                h(
                    "ul",
                    *[
                        h("li", f"{line.quantity} × {line.name}, {price(line.price_cents)} each")
                        for line in order.lines
                    ],
                    style=Style(margin=0, padding_left="lg"),
                ),
                Row(
                    Text(f"Ships to: {order.address}", muted=True, size="sm"),
                    Spacer(),
                    Text(price(order.total_cents), weight=800),
                    Button("Pay now", size="sm", on_click=self.pay(order)) if order.status == "pending" else None,
                ),
                key=order.id,
                style=FLAT_CARD | Style(gap="sm"),
            )
            for order in self.orders
        ]
        return Shell(
            Heading("Your orders", level=1),
            self.banner(),
            Text(self.problem, role="alert", color="danger") if self.problem else None,
            Column(*cards, gap="md") if cards else Text("No orders yet.", muted=True),
        )
