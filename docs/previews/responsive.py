"""A page that looks different on a phone."""

from rational import Badge, Button, Heading, Row, Style, Text

TITLE = Style(
    padding="lg",
    background="surface_alt",
    border_radius="md",
    grow=1,
    viewport={"mobile": Style(padding="sm", background="primary", color="on_primary")},
)

Row(
    Heading("Orders", level=1, style=TITLE),
    Row(Badge("3 open", tone="warning"), Text("Updated today", muted=True, size="sm")),
    Button("New order"),
    collapse="mobile",
)
