"""A guestbook in MongoDB. Install the driver with: pip install pymongo"""

import os

from pydantic import BaseModel, Field
from pymongo import AsyncMongoClient

from rational import App, Button, Column, Container, Form, Heading, Input, Page, State, Text
from rational.backend import Service, remote

app = App(title="Guestbook")
client = AsyncMongoClient(
    os.environ.get("MONGODB_URL", "mongodb://localhost:27017"),
    serverSelectionTimeoutMS=5000,  # how long a request waits for a server that is down
)
entries = client["guestbook"]["entries"]


@app.on_startup
async def create_index() -> None:
    await entries.create_index("name")


@app.on_shutdown
async def disconnect() -> None:
    await client.close()


@app.health.check
async def mongodb() -> None:  # /_rational/ready answers 503 while MongoDB does not
    await client.admin.command("ping")


class Entry(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    message: str = Field(min_length=1, max_length=280)


@app.service
class Guestbook(Service):
    @remote(method="GET")
    async def by(self, name: str) -> list[Entry]:  # str: {"$ne": ""} is text, never an operator
        return [Entry(**row) async for row in entries.find({"name": name}).limit(50)]

    async def newest(self) -> list[Entry]:
        return [Entry(**row) async for row in entries.find().sort("_id", -1).limit(50)]

    async def sign(self, entry: Entry) -> None:
        await entries.insert_one(entry.model_dump())


@app.page("/")
class Home(Page):
    entries = State(factory=list)

    async def mount(self):
        self.entries = await self.use(Guestbook).newest()

    async def sign(self, form: Entry):
        await self.use(Guestbook).sign(form)
        await self.mount()

    def render(self):
        return Container(
            Heading("Guestbook", level=1),
            Form(Input("Name"), Input("Message"), Button("Sign", type="submit"), on_submit=self.sign),
            Column(*[Text(f"{entry.name}: {entry.message}") for entry in self.entries]),
        )


if __name__ == "__main__":
    app.run()
