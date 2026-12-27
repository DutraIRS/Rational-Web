"""A page with a bit of everything: the theme gallery shows it in every theme."""

from rational import (
    Avatar,
    Badge,
    Button,
    Card,
    Checkbox,
    Column,
    Grid,
    Heading,
    Input,
    Link,
    Row,
    Select,
    Spacer,
    Table,
    Tabs,
    Text,
)

ORDERS = [
    ("Ada", "12 rolls", "Paid", "success"),
    ("Alan", "1 cake", "Late", "warning"),
    ("Kurt", "—", "Void", "danger"),
]

Column(
    Row(Heading("Bakery", level=1), Badge("Open", tone="success"), Spacer(), Avatar("Grace Hopper")),
    Text("Fresh bread, every morning. ", Link("See what is in the oven", href="/oven"), "."),
    Row(
        *[Button(name.title(), variant=name) for name in ("primary", "secondary", "outline", "ghost", "danger")],
        Button("Disabled", disabled=True),
        gap="sm",
        wrap=True,
    ),
    Grid(
        Card(
            Input("Name", placeholder="Grace Hopper"),
            Select("Bread", ["Rye", "Sourdough", "Baguette"], help="Baked at five in the morning"),
            Checkbox("Slice it", checked=True),
            Button("Order", full_width=True),
            title="New order",
            title_level=2,
        ),
        Card(
            Tabs(
                [
                    (
                        "Today",
                        Table(
                            ["Name", "Order", "Status"],
                            [[name, order, Badge(status, tone=tone)] for name, order, status, tone in ORDERS],
                            caption="Orders of today",
                        ),
                    ),
                    ("Tomorrow", Text("No orders yet.", muted=True)),
                ],
                id="orders",
            ),
            title="Orders",
            title_level=2,
        ),
        min_column_width=280,
    ),
    gap="lg",
)
