Component gallery
=================

Every built-in component that has a look, with the code that makes it. Choose a theme in the menu above any preview: the
others that have it follow, here and on the other pages. They are light or dark as these docs are.

.. live-index::

The names in the examples come from ``rational``: ``from rational import Button, Row``. A preview has no server behind
it, so what the browser does by itself works, such as tabs, menus and dialogs, and a handler of yours would run in an
app but does not here.

Text and headings
-----------------

.. live::

   Column(
       Heading("A page has one of these", level=1),
       Heading("A section", level=2),
       Heading("A part of it", level=3),
       Text("Plain text."),
       Text("Large and bold.", size="lg", weight=700),
       Text("Small and muted.", size="sm", muted=True),
       Text("Text with a ", Link("link", href="/docs"), " and some ", Text("emphasis", tag="em"), "."),
       gap="sm",
   )

Buttons
-------

.. live::

   Row(
       Button("Primary"),
       Button("Secondary", variant="secondary"),
       Button("Outline", variant="outline"),
       Button("Ghost", variant="ghost"),
       Button("Danger", variant="danger"),
       wrap=True,
   )

Three sizes, one that is off, and a link that looks like a button:

.. live::

   Row(
       Button("Small", size="sm"),
       Button("Medium"),
       Button("Large", size="lg"),
       Button("Disabled", disabled=True),
       ButtonLink("A link", href="/docs", variant="outline"),
       wrap=True,
   )

``full_width=True`` takes all the room there is:

.. live::

   Button("Create account", full_width=True)

Badges
------

.. live::

   Row(
       Badge("Draft"),
       Badge("New", tone="primary"),
       Badge("Paid", tone="success"),
       Badge("Late", tone="warning"),
       Badge("Refused", tone="danger"),
       wrap=True,
   )

Avatars
-------

Initials, or a picture with ``src=``.

.. live::

   Row(Avatar("Ada Lovelace", size=28), Avatar("Grace Hopper"), Avatar("Alan Turing", size=64))

Images
------

An image is never wider than its container. ``alt`` is required.

.. live::

   Image("../_static/logo.svg", alt="The owl of Athena, the logo of Rational Web", width=96, height=96)

Cards
-----

.. live::

   Grid(
       Card(Text("A card is a box for things that belong together.")),
       Card(Text("With a title it is a section, with a heading."), title="Starter"),
       Card(
           Text("A style changes one card only."),
           title="Pro",
           style=Style(border="2px solid var(--rw-color-primary)", shadow="lg"),
       ),
       min_column_width=180,
   )

Rows and columns
----------------

``Row`` puts things side by side and ``Column`` one below another. ``Spacer`` takes the room that is left.

.. live::

   Column(
       Row(Badge("One"), Badge("Two"), Badge("Three")),
       Row(Badge("Left"), Spacer(), Badge("Right")),
       Row(Badge("One"), Badge("Two"), Badge("Three"), justify="between"),
       Column(Badge("Above"), Badge("Below"), gap="xs"),
       gap="lg",
   )

Grids
-----

``min_column_width=`` puts as many columns as fit; ``columns=`` puts that many, and one on a phone.

.. live::

   Grid(*[Card(Text(f"Item {i}")) for i in range(1, 7)], min_column_width=160)

Dividers
--------

.. live::

   Column(Text("Before"), Divider(), Text("After"), gap="none")

Disclosures
-----------

Click a line to open it. It needs no JavaScript.

.. live::

   Column(
       Disclosure("What does it cost?", Text("Nothing. It is in the public domain."), open=True),
       Disclosure("Do I have to write JavaScript?", Text("No.")),
   )

Forms
-----

.. live::

   Form(
       Input("Email", type="email", placeholder="you@example.com", help="We never share it"),
       Select("Plan", [("free", "Free"), ("pro", "Pro")], value="pro"),
       Textarea("Message", rows=3),
       Checkbox("Send me the news", checked=True),
       Button("Send", type="submit"),
   )

A field with an error, and one that is off:

.. live::

   Column(
       Input("User name", value="ada lovelace", error="Use letters and digits only"),
       Input("Country", value="Portugal", disabled=True),
   )

``ModelForm`` makes the fields from a Pydantic model:

.. live::

   from typing import Literal

   from pydantic import BaseModel, Field


   class Booking(BaseModel):
       name: str = Field(title="Your name", max_length=40)
       guests: int = Field(2, title="Guests", ge=1, le=8, description="Up to eight")
       table: Literal["Inside", "Outside"] = Field("Inside", title="Table")
       birthday: bool = Field(False, title="It is a birthday")


   ModelForm(Booking, submit_label="Book")

File inputs
-----------

Each file is sent as soon as it is chosen (:doc:`uploads`).

.. live::

   def save(file: UploadedFile):
       print(file.name)


   FileInput("Photo", accept=["image/png", "image/jpeg"], on_upload=save, help="A PNG or a JPEG")

Radio buttons and checkboxes
----------------------------

.. live::

   Grid(
       RadioGroup("Size", ["Small", "Medium", "Large"], value="Medium"),
       CheckboxGroup("Toppings", ["Olives", "Basil", "Onions", "Capers"], value=["Basil"], columns=2),
   )

Date pickers
------------

The browser's own date field.

.. live::

   from datetime import date

   DatePicker("Start", value=date(2026, 3, 14), min=date(2026, 1, 1), help="From January on")

Comboboxes
----------

Type to narrow the list, then pick with the mouse or the arrow keys.

.. live::
   :height: 300
   :click: input[role=combobox]

   Combobox("City", ["Amsterdam", "Berlin", "Lisbon", "London", "Madrid", "Paris", "Porto"], placeholder="Try Lo")

Tables
------

.. live::

   Table(
       ["Name", "Role", "Status"],
       [
           ["Ada", "Admin", Badge("Active", tone="success")],
           ["Grace", "Editor", Badge("Invited", tone="warning")],
       ],
       caption="People",
   )

Data grids
----------

Sorting, pages and selection, for rows that come from a database (:doc:`more-components`).

.. live::

   PEOPLE = [
       {"id": 1, "name": "Ada", "role": "Admin"},
       {"id": 2, "name": "Alan", "role": "Editor"},
       {"id": 3, "name": "Grace", "role": "Editor"},
   ]


   def ignore(value):
       """An app would load other rows here."""


   DataGrid(
       [GridColumn("name", "Name", sortable=True), GridColumn("role", "Role", sortable=True)],
       PEOPLE,
       caption="People",
       total=9,
       page=2,
       page_size=3,
       sort="name",
       selected={2},
       on_sort=ignore,
       on_page=ignore,
       on_select=ignore,
   )

Long lists
----------

``VirtualList`` keeps only the rows in view, and a screenful on each side, in the page, so that it can have thousands.
The server draws the next ones, so the rows of this preview end early.

.. live::

   VirtualList(
       rows=[f"Line {i}" for i in range(1, 1001)],
       render_row=Text,
       row_height=28,
       height=170,
       label="Log",
   )

Lists to put in order
---------------------

Drag a row, move it with the keyboard, or use its buttons. This one is a :doc:`client component <client-components>`,
so it works here too.

.. live:: previews/tasks.py

.. literalinclude:: previews/tasks.py

Tabs
----

.. live::

   Tabs(
       [
           ("Profile", Text("Your name and picture.")),
           ("Security", Text("Your password and passkeys.")),
           ("Billing", Text("Your invoices.")),
       ],
       id="settings",
   )

Menus
-----

.. live::
   :height: 220
   :click: #actions-button

   Menu(
       "Actions",
       MenuItem("Rename"),
       MenuItem("Duplicate"),
       MenuItem("Open", href="/open"),
       id="actions",
   )

Dialogs
-------

.. live::
   :height: 300
   :click: button

   Column(
       Button("Delete the project", variant="danger", on_click=js.open_dialog("#sure")),
       Modal(
           Text("Its files are deleted too. This cannot be undone."),
           Row(
               Button("Keep it", variant="outline", on_click=js.close_dialog("#sure")),
               Button("Delete", variant="danger"),
               justify="end",
           ),
           id="sure",
           title="Delete the project?",
       ),
   )

Toasts
------

They appear in the corner of the page.

.. live::
   :height: 280

   Toasts(
       Toast("Copied"),
       Toast("Saved", tone="success"),
       Toast("Almost full", tone="warning"),
       Toast("Not sent", tone="danger"),
   )

Skeletons
---------

What to show while something loads, for example as the ``fallback`` of a ``Suspense`` (:doc:`concurrency`).

.. live::

   Row(
       Skeleton(width="48px", height="48px", style=Style(border_radius="full", shrink=0)),
       Column(Skeleton(width="40%"), Skeleton(), style=Style(grow=1)),
   )
