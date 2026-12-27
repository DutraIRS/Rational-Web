"""The guestbook's pages as plain files, for a static host. Write them with: python front.py --export site/"""

from rational import (
    App,
    Button,
    ClientComponent,
    Column,
    Container,
    Form,
    Heading,
    Input,
    Page,
    RemoteError,
    State,
    Text,
)

from guestbook import Guestbook, database

app = App(title="Guestbook", database=database)
app.service(Guestbook)  # python front.py --dev answers /api itself; online, api.py does


class Book(ClientComponent):
    entries = State(factory=list)
    notice = State("")

    async def hydrated(self):  # in the browser: the exported file holds no entries
        await self.reload()

    async def reload(self):
        try:
            self.entries = await self.remote(Guestbook.entries)
        except RemoteError as e:
            self.notice = e.message

    async def sign(self, form):
        try:
            await self.remote(Guestbook.sign, name=form["name"], message=form["message"])
        except RemoteError as e:
            self.notice = e.message
            return
        self.notice = "Thank you"
        await self.reload()

    def render(self):
        return Column(
            Form(
                Input("Name", required=True),
                Input("Message", required=True),
                Button("Sign", type="submit"),
                on_submit=self.sign,
            ),
            Text(self.notice, role="status"),
            Column(*[Text(f"{entry['name']}: {entry['message']}") for entry in self.entries]),
        )


@app.page("/")
class Home(Page):
    def render(self):
        return Container(Heading("Guestbook", level=1), Book(), tag="main")


if __name__ == "__main__":
    app.run()
