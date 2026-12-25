"""The shop that ``production.py`` puts under load, wired for several workers as docs/howto/workers.rst says.

A click reads and writes the session (Redis), saves the page's snapshot (Redis) and changes a row (PostgreSQL): what a
click in a real shop costs, not the least that one can.

``REDIS_URL``, ``DATABASE_URL``  where they are
``BUS``           ``redis`` (the default) or ``postgres``: what carries messages between the workers
``WEBSOCKET=1``   push over a WebSocket, not over server-sent events
``PAGE_TTL``, ``MAX_PAGES``  the ``Limits`` of the same name
``REAL_LIMITS=1`` keep the limits per address, which a test from one computer runs into
"""

import asyncio
import os

from sqlalchemy import String, select, text, update
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from rational import (
    App,
    Button,
    Column,
    Component,
    Heading,
    Limits,
    Main,
    Page,
    PersistentSessionStore,
    PostgresBus,
    RedisBus,
    RedisSessionDriver,
    Row,
    State,
    Text,
)
from rational.backend.database import Database
from rational.bots import Limiter

REDIS_URL, DATABASE_URL = os.environ["REDIS_URL"], os.environ["DATABASE_URL"]
PRODUCTS = 40


class Base(DeclarativeBase):
    pass


class Product(Base):
    __tablename__ = "load_products"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    sold: Mapped[int] = mapped_column(default=0)


limits = Limits(page_ttl=int(os.environ.get("PAGE_TTL", "1800")), max_pages=int(os.environ.get("MAX_PAGES", "20000")))
if not os.environ.get("REAL_LIMITS"):
    limits = Limits(
        page_ttl=limits.page_ttl,
        max_pages=limits.max_pages,
        max_new_pages=limits.max_pages,
        pages_per_ip=None,
        new_visitor_pages=None,
    )

driver = RedisSessionDriver(url=REDIS_URL)
app = App(
    title="Shop",
    database=Database(DATABASE_URL, pool_size=10, max_overflow=10),
    session_store=PersistentSessionStore(driver),
    page_snapshots=driver,
    bus=PostgresBus(DATABASE_URL) if os.environ.get("BUS") == "postgres" else RedisBus(url=REDIS_URL),
    live_session=True,
    websocket=bool(os.environ.get("WEBSOCKET")),
    limits=limits,
)
app.limiter = Limiter(driver)


@app.on_startup
async def fill() -> None:
    """The products, made by whichever worker is first."""
    async with app.db.transaction() as db:
        await db.execute(text("SELECT pg_advisory_xact_lock(4242)"))
        await db.run_sync(lambda session: Base.metadata.create_all(session.connection()))
        if (await db.scalar(select(Product.id).limit(1))) is None:
            db.add_all(Product(name=f"Product {n}") for n in range(1, PRODUCTS + 1))


class Cart(Component):
    items = State(0, scope="session")

    def add(self) -> None:
        self.items += 1

    def render(self):
        return Row(Text(f"In the cart: {self.items}"), Button("Add", on_click=self.add))


@app.page("/")
class Shop(Page):
    items = State(0, scope="session")
    products = State(factory=list)

    async def mount(self) -> None:
        async with self.context.db.session() as db:
            self.products = [[p.id, p.name, p.sold] for p in await db.scalars(select(Product).order_by(Product.id))]

    async def buy(self, index: int) -> None:
        async with self.context.db.transaction() as db:
            change = update(Product).where(Product.id == self.products[index][0]).values(sold=Product.sold + 1)
            sold = await db.scalar(change.returning(Product.sold))
        self.products = [[*p[:2], sold] if i == index else p for i, p in enumerate(self.products)]
        self.items += 1

    def render(self):
        return Main(
            Heading("Shop", level=1),
            Text(f"In the cart: {self.items}"),
            Column(
                *(
                    Row(Text(name), Text(f"{sold} sold"), Button("Buy", on_click=lambda i=i: self.buy(i)), key=key)
                    for i, (key, name, sold) in enumerate(self.products)
                )
            ),
        )


@app.page("/cart")
class CartPage(Page):
    """Two tabs of one visitor: an "Add" in one shows in the other, through the bus."""

    def render(self):
        return Main(Heading("Cart", level=1), Cart())


@app.page("/live")
class Clock(Page):
    """A page that the server updates every second."""

    ticks = State(0)

    def mount(self) -> None:
        self.run_task(self.tick)

    async def tick(self) -> None:
        while True:
            await asyncio.sleep(1)
            self.ticks += 1

    def render(self):
        return Main(Heading("Clock", level=1), Text(f"{self.ticks} seconds"))


if __name__ == "__main__":
    app.run()
