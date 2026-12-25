"""Browsing is public; checkout and order history need a signed-in customer.

The ``@remote`` methods are also a JSON API under ``/api/shop/...``.
"""

import logging

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from rational import FieldError, NotFound, RemoteError
from rational.backend import Service, remote
from rational.stripe import StripeError

from .orders import cancel_order
from .payments import payments
from models import Order, OrderLine, OrderOut, Product, ProductOut, Sort

log = logging.getLogger(__name__)
NO_PAYMENTS = "Payments are not available right now. You have not been charged."

ORDERING = {
    "name": Product.name,
    "price-asc": Product.price_cents,
    "price-desc": Product.price_cents.desc(),
}


class ShopService(Service):
    """Catalog, checkout and orders."""

    @remote(method="GET")
    async def products(self, q: str = "", category: str = "", sort: Sort = "name") -> list[ProductOut]:
        """Search the catalog by name, optionally within a category."""
        query = select(Product).order_by(ORDERING.get(sort, Product.name), Product.id)
        if q.strip():
            query = query.where(Product.name.ilike(f"%{q.strip()}%"))  # a bound parameter: no SQL injection
        if category:
            query = query.where(Product.category == category)
        async with self.db.session() as db:
            return [ProductOut.model_validate(p) for p in await db.scalars(query)]

    @remote(method="GET")
    async def categories(self) -> list[str]:
        """Every category, alphabetically."""
        async with self.db.session() as db:
            return list(await db.scalars(select(Product.category).distinct().order_by(Product.category)))

    @remote(method="GET")
    async def product(self, product_id: int) -> ProductOut:
        """One product."""
        async with self.db.session() as db:
            product = await db.get(Product, product_id)
        if product is None:
            raise NotFound("No such product")
        return ProductOut.model_validate(product)

    async def products_by_id(self, ids: list[int]) -> dict[int, ProductOut]:
        if not ids:
            return {}
        async with self.db.session() as db:
            rows = await db.scalars(select(Product).where(Product.id.in_(ids)))
            return {p.id: ProductOut.model_validate(p) for p in rows}

    @remote(auth="required")
    async def checkout(self, items: dict[int, int], address: str) -> OrderOut:
        """Place an order for ``{product_id: quantity}``. Stock is checked and reserved atomically.

        The order is "pending" until it is paid at its ``pay_url``, or "confirmed" at once if the shop takes no
        payments.
        """
        items = {pid: qty for pid, qty in items.items() if qty > 0}
        if not items:
            raise RemoteError("Your cart is empty")
        if len(address.strip()) < 10:
            raise FieldError("address", "Please enter a full shipping address")
        async with self.db.transaction() as db:  # all or nothing: any error below rolls everything back
            # Locked until the end: on PostgreSQL two customers could otherwise both read "1 left".
            wanted = select(Product).where(Product.id.in_(items)).order_by(Product.id).with_for_update()
            products = {p.id: p for p in await db.scalars(wanted)}
            status = "pending" if payments.stripe else "confirmed"
            order = Order(customer=self.user, address=address.strip(), total_cents=0, status=status, lines=[])
            for product_id, quantity in items.items():
                product = products.get(product_id)
                if product is None:
                    raise RemoteError("A product in your cart is no longer available")
                if product.stock < quantity:
                    raise RemoteError(f"Only {product.stock} left of “{product.name}”")
                product.stock -= quantity
                order.lines.append(
                    OrderLine(
                        product_id=product.id,
                        name=product.name,
                        quantity=quantity,
                        price_cents=product.price_cents,
                    )
                )
                order.total_cents += quantity * product.price_cents
            db.add(order)
            await db.flush()
            placed = OrderOut.model_validate(order)
        if placed.status == "pending":  # Stripe is asked after the transaction, which would lock the shop meanwhile
            try:
                placed.pay_url = await payments.page(placed)
            except StripeError as error:  # nobody has seen a payment page, so nobody can pay: undo the order
                log.warning("order %s has no payment page: %s", placed.id, error)
                await cancel_order(self.db, placed.id)
                raise RemoteError(NO_PAYMENTS) from error
        return placed

    @remote(auth="required")
    async def payment_page(self, order_id: int) -> str:
        """The address where one of your orders is paid: the same page that ``checkout`` gave."""
        order = next((o for o in await self.my_orders() if o.id == order_id), None)
        if order is None or order.status != "pending" or payments.stripe is None:
            raise NotFound("No such order to pay")
        try:
            return await payments.page(order)
        except StripeError as error:  # the order stays: its page may be open in another tab, and be paid there
            raise RemoteError(NO_PAYMENTS) from error

    @remote(method="GET", auth="required")
    async def my_orders(self) -> list[OrderOut]:
        """Your orders, newest first."""
        query = (
            select(Order)
            .where(Order.customer == self.user)
            .options(selectinload(Order.lines))  # one extra query for all lines, not one per order
            .order_by(Order.id.desc())
        )
        async with self.db.session() as db:
            return [OrderOut.model_validate(o) for o in await db.scalars(query)]
