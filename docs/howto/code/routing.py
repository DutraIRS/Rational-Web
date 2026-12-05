"""The routing how-to: every route, redirect and 404 the page describes, in one runnable file.

Run:  python routing.py --dev
"""

from enum import StrEnum
from typing import Annotated

from pydantic import Field

from rational import (
    App,
    Button,
    Column,
    Container,
    Heading,
    Input,
    Link,
    NotFound,
    Page,
    Router,
    State,
    Text,
    local_path,
    redirect,
)
from rational.errors import Redirect

PEOPLE = {1: "Ada", 2: "Grace"}
FILES = ["docs/intro.txt", "docs/guide/setup.txt"]

app = App(title="Routing", login_path="/login")  # where auth="required" pages send visitors


class Section(StrEnum):
    news = "news"
    sport = "sport"


@app.page("/")
class Home(Page):
    def render(self):
        return Container(
            Heading("Routing", level=1),
            Column(
                Link("Ada", href=app.url_for(Person, person_id=1)),
                Link("Setup guide", href=app.url_for(FilePage, where="docs/guide/setup.txt")),
                Link("Search", href="/search"),
                gap="sm",
            ),
        )


@app.page("/people/new")  # a fixed path goes before the parameter route that would also match it
class NewPerson(Page):
    def render(self):
        return Text("A form for a new person")


@app.page("/people/{person_id}")
class Person(Page):
    person_id: Annotated[int, Field(ge=1)]  # /people/abc and /people/0 are 404s

    def mount(self):
        if self.person_id not in PEOPLE:
            raise NotFound("Nobody has that number")  # a 404 page with this message

    def render(self):
        return Text(f"This is {PEOPLE[self.person_id]}")


@app.page("/files/{where:path}")  # `:path` lets the value contain slashes
class FilePage(Page):
    where: str

    def render(self):
        return Text(f"File: {self.where}")


@app.page("/{section}/latest")
class Latest(Page):
    section: Section  # an enum: only "news" and "sport" match

    def render(self):
        return Text(f"The latest {self.section.value}")


@app.page("/old-about")
class OldAbout(Page):
    def mount(self):
        raise Redirect("/about", status=301)  # moved for good: search engines update their links

    def render(self):
        return Text("never shown")


@app.page("/about")
class About(Page):
    def render(self):
        return Text("About this site")


@app.page("/login")
class Login(Page):
    next_url = State("/")

    def mount(self):  # here the request is the page's own, so ?next=... is in it
        self.next_url = local_path(self.context.request.query_params.get("next"), "/")  # never another site

    def sign_in(self):
        self.context.session.login("demo")
        self.navigate(self.next_url)

    def render(self):
        return Column(Text("Sign in to continue"), Button("Sign in", on_click=self.sign_in))


@app.page("/members", auth="required")
class Members(Page):
    def render(self):
        return Text("Members only")


@app.page("/search")
class Search(Page):
    q = State("", query="q")  # kept in the URL as ?q=...
    page = State(1, query="page")

    def type(self, value: str):
        self.q = value
        self.page = 1

    def next(self):
        self.page += 1

    def render(self):
        return Column(
            Input("Search", value=self.q, on_input=self.type),
            Text(f"Results for {self.q!r}, page {self.page}"),
            Button("Next page", on_click=self.next),
        )


@app.page("/go-home")
class GoHome(Page):
    def mount(self):
        raise redirect("/")  # 303: the browser asks for "/" next

    def render(self):
        return Text("never shown")


# Nested routers: /help/v1/...
help_pages = Router(prefix="/help")
v1 = Router(prefix="/v1")


@v1.page("/")
class HelpIndex(Page):
    def render(self):
        return Text("Help, version 1")


@v1.page("/{topic}")
class HelpTopic(Page):
    topic: str

    def render(self):
        return Text(f"Help about {self.topic}")


help_pages.include(v1)
app.include(help_pages)


@app.page("/docs/{slug}.html", paths=[{"slug": "intro"}, {"slug": "setup"}])  # what a static export writes
class Doc(Page):
    slug: str

    def render(self):
        return Text(f"Doc: {self.slug}")


@app.page("/{missing:path}")  # last, so that it only gets what no other page took
class NotFoundPage(Page):
    missing: str
    status = 404

    def render(self):
        return Container(Heading("Page not found", level=1), Text(f"There is nothing at /{self.missing}."))


if __name__ == "__main__":
    app.run()
