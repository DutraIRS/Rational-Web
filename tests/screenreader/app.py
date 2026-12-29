"""The pages that real screen readers go through: see screenreader.spec.mjs and safari.spec.mjs."""

import sys
from datetime import date

from pydantic import BaseModel, Field
from sqlalchemy import String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import StaticPool

from rational import (
    App,
    Button,
    Checkbox,
    CheckboxGroup,
    Combobox,
    DataGrid,
    DatePicker,
    Disclosure,
    Form,
    GridColumn,
    Heading,
    Input,
    Link,
    Main,
    Menu,
    MenuItem,
    Modal,
    Page,
    RadioGroup,
    Select,
    SortableList,
    State,
    Tabs,
    Text,
    Toast,
    Toasts,
    js,
)
from rational.admin import Admin
from rational.backend.database import Database, Repository

database = Database("sqlite+aiosqlite://", poolclass=StaticPool)  # in memory
app = App(
    title="Screen readers",
    client_nav="--full-loads" not in sys.argv,
    secret_key="only-for-the-screen-reader-tests",
    database=database,
)
START = Link("Start", href="#start", id="start")  # where the focus is put, so that the next Tab has a known place
PEOPLE = [{"id": 1, "name": "Ada", "role": "Admin"}, {"id": 2, "name": "Bob", "role": "User"}]


class Order(BaseModel):
    email: str = Field(min_length=3)
    copies: int = Field(ge=1)


@app.page("/order")
class OrderPage(Page):
    """A refused form, then an accepted one."""

    title = "Order"
    saved = State(False)
    failed = State(False)

    def order(self, form: Order) -> None:
        self.saved = True

    def cancel(self) -> None:
        self.failed = True

    def render(self):
        return Main(
            START,
            Heading("Order", level=1),
            Form(
                Input("Email", help="We never share it"),
                Input("Copies", help="At least one"),
                Button("Send", type="submit"),
                on_submit=self.order,
            ),
            Button("Cancel", on_click=self.cancel),
            Toasts(
                Toast("Thank you", tone="success") if self.saved else None,
                Toast("Too late", tone="danger") if self.failed else None,
            ),
            Link("Terms", href="/terms"),
        )


@app.page("/terms")
class Terms(Page):
    title = "Terms"

    def render(self):
        return Main(Heading("Terms", level=1), Text("Be kind."))


@app.page("/basket")
class Basket(Page):
    """A link and a button that lead to another page."""

    title = "Basket"

    def render(self):
        return Main(
            START,
            Heading("Basket", level=1),
            Link("Read on", href="/order"),
            Button("Pay", on_click=lambda: self.navigate("/order")),
        )


@app.page("/fields")
class Fields(Page):
    title = "Fields"

    def render(self):
        return Main(
            START,
            Heading("Fields", level=1),
            Form(
                Select("Plan", ["Free", "Pro"], help="Billed monthly"),
                Checkbox("Subscribe"),
                RadioGroup("Size", ["Small", "Large"], help="Of the shirt"),
                CheckboxGroup("Toppings", ["Cheese", "Olives"], help="Any of them"),
                Combobox("City", [("ber", "Berlin"), ("par", "Paris")], help="Type to filter"),
                DatePicker("Start", min=date(2026, 1, 1)),
                on_submit=lambda: None,
            ),
        )


@app.page("/widgets")
class Widgets(Page):
    title = "Widgets"
    names = State(factory=lambda: ["Alpha", "Beta", "Gamma"])

    def render(self):
        return Main(
            START,
            Heading("Widgets", level=1),
            Tabs([("First", Text("The first panel")), ("Second", Text("The second panel"))], id="tabs"),
            Menu("Actions", MenuItem("Rename"), MenuItem("Remove"), id="menu"),
            Button("Open dialog", on_click=js.open_dialog("#dialog")),
            Modal(Text("This cannot be undone"), Button("Delete it"), id="dialog", title="Are you sure?"),
            Disclosure("More", Text("Hidden text")),
            SortableList(
                items=self.names,
                item_key=str,
                render_item=Text,
                on_reorder=lambda names: setattr(self, "names", names),
                label="Priorities",
            ),
        )


@app.page("/grid")
class Grid(Page):
    title = "Grid"
    sort = State("name")
    number = State(1)

    def render(self):
        return Main(
            START,
            Heading("Grid", level=1),
            DataGrid(
                [GridColumn("name", "Name", sortable=True), GridColumn("role", "Role")],
                PEOPLE if self.sort == "name" else PEOPLE[::-1],
                caption="People",
                total=40,
                page=self.number,
                page_size=10,
                sort=self.sort,
                on_sort=lambda key: setattr(self, "sort", key),
                on_page=lambda number: setattr(self, "number", number),
            ),
        )


class Base(DeclarativeBase):
    pass


class Book(Base):
    __tablename__ = "books"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(100))
    lent: Mapped[bool] = mapped_column(default=False)


@app.on_startup
async def fill() -> None:
    await database.create_all(Base)
    for title in ("Dune", "Emma"):
        await Repository(database, Book).add(title=title)


@app.authenticate
def who(context):
    session = context.peek_session()
    return session.user if session is not None else None


@app.page("/login")
class Login(Page):
    """Opening it signs in: the tests go through the sign-in pages of an example instead."""

    def mount(self) -> None:
        self.context.session.login("ada")

    def render(self):
        return Main(Heading("Signed in", level=1))


Admin(app, database, auth="required").register(Book)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, port=int(sys.argv[1]), log_level="warning")
