"""What happens to an order after it is placed. Each change happens once, however often it is asked for: the
``WHERE`` looks at the order's status, so only the first of two calls finds an order to change."""

from sqlalchemy import select, update

from models import Order, OrderLine, Product


async def confirm_order(database, order_id: int) -> None:
    """The order is paid."""
    async with database.transaction() as db:
        await db.execute(
            update(Order).where(Order.id == order_id, Order.status == "pending").values(status="confirmed")
        )


async def cancel_order(database, order_id: int) -> None:
    """The order will not be paid: its stock goes back to the shop."""
    async with database.transaction() as db:
        cancelled = await db.execute(
            update(Order).where(Order.id == order_id, Order.status == "pending").values(status="cancelled")
        )
        if cancelled.rowcount == 0:  # already paid, or already cancelled
            return
        for line in await db.scalars(select(OrderLine).where(OrderLine.order_id == order_id)):
            await db.execute(
                update(Product).where(Product.id == line.product_id).values(stock=Product.stock + line.quantity)
            )
