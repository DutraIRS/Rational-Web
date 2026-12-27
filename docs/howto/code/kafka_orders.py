"""Orders sent to Kafka. Install the client with: pip install aiokafka

Run the app:     python kafka_orders.py --dev
Run the reader:  python kafka_orders.py read
"""

import asyncio
import os
import sys

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from pydantic import BaseModel, Field

from rational import App, Button, Container, Form, Heading, Input, Page, State, Text

TOPIC = "orders"
SETTINGS = {"bootstrap_servers": os.environ.get("KAFKA_BOOTSTRAP", "localhost:9092")}


class Order(BaseModel):
    product: str = Field(min_length=1, max_length=80)
    copies: int = Field(ge=1, le=99)


class Orders:
    """The app's one producer. It needs a running event loop, so it is made when the app starts."""

    producer: AIOKafkaProducer

    async def connect(self) -> None:
        self.producer = AIOKafkaProducer(**SETTINGS, acks="all", enable_idempotence=True)
        await self.producer.start()

    async def disconnect(self) -> None:
        await self.producer.stop()  # sends what is still waiting

    async def send(self, order: Order) -> None:
        # The same key goes to the same partition, so the orders of one product stay in order.
        await self.producer.send_and_wait(TOPIC, order.model_dump_json().encode(), key=order.product.encode())


app = App(title="Orders")
orders = Orders()
app.on_startup(orders.connect)
app.on_shutdown(orders.disconnect)


@app.page("/")
class Home(Page):
    sent = State("")

    async def order(self, form: Order):
        await orders.send(form)
        self.sent = f"Ordered: {form.copies} × {form.product}"

    def render(self):
        return Container(
            Heading("Order", level=1),
            Form(
                Input("Product"),
                Input("Copies", type="number", value=1),
                Button("Order", type="submit"),
                on_submit=self.order,
            ),
            Text(self.sent, role="status"),
        )


async def read(handle) -> None:
    """Give every order to ``handle``. Readers of one group share the orders between them."""
    consumer = AIOKafkaConsumer(
        TOPIC, **SETTINGS, group_id="warehouse", enable_auto_commit=False, auto_offset_reset="earliest"
    )
    async with consumer:
        async for message in consumer:
            await handle(Order.model_validate_json(message.value))
            await consumer.commit()  # after the work: a crash repeats an order, and never loses one


async def pack(order: Order) -> None:
    print(f"packing {order.copies} × {order.product}", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["read"]:
        asyncio.run(read(pack))
    else:
        app.run()
