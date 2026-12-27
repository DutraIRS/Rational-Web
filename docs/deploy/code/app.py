"""The guestbook as one server: pages, events and API. Locally: python app.py --dev"""

import os

from rational import (
    App,
    Button,
    Column,
    Container,
    Form,
    Heading,
    Input,
    Page,
    PersistentSessionStore,
    RedisSessionDriver,
    State,
    Text,
)
from rational.bots import Limiter

from guestbook import Entry, Guestbook, database

REDIS_URL = os.environ.get("REDIS_URL")
driver = RedisSessionDriver(url=REDIS_URL) if REDIS_URL else None  # without Redis: the process's memory

app = App(
    title="Guestbook",
    database=database,
    session_store=PersistentSessionStore(driver) if driver else None,  # sessions outlive a deploy
    page_snapshots=driver,  # and so do open pages
)
if driver:
    app.limiter = Limiter(driver)  # @limit counts across instances
app.service(Guestbook)


@app.page("/")
class Home(Page):
    entries = State(factory=list)

    async def mount(self):
        self.entries = await self.use(Guestbook).entries()

    async def sign(self, form: Entry):
        await self.use(Guestbook).sign(form.name, form.message)
        await self.mount()

    def render(self):
        return Container(
            Heading("Guestbook", level=1),
            Form(
                Input("Name", required=True),
                Input("Message", required=True),
                Button("Sign", type="submit"),
                on_submit=self.sign,
                key=len(self.entries),
            ),
            Column(*[Text(f"{entry.name}: {entry.message}") for entry in self.entries]),
            tag="main",
        )


if __name__ == "__main__":
    app.run(timeout_keep_alive=75)  # longer than the 60 s that AWS's load balancer keeps a quiet connection
