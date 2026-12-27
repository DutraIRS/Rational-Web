Admin panel
===========

:class:`~rational.admin.Admin` makes pages to browse, search, add, edit and delete the rows of your
SQLAlchemy models. You don't write them::

    from rational import App, role
    from rational.admin import Admin

    app = App(database="postgresql+asyncpg://...")

    admin = Admin(app, auth=role("admin"))
    admin.register(Note)
    admin.register(User, columns=["id", "name", "email"], readonly=["created"])

Each model you register gets three pages under ``/admin``:

* ``/admin/<table>`` lists the rows (``blog_posts`` is ``/admin/blog-posts``): columns sort when you click their header,
  the list comes a page at a time, a search box looks in the text columns, and rows you tick can be deleted together.
* ``/admin/<table>/new`` adds a row, with a form built from the columns.
* ``/admin/<table>/<key>`` edits one row, or deletes it.

``/admin`` itself shows a card per model, with how many rows it has, and one per `page of your own`_.
``/admin/diagrams`` draws the database's tables and the app's classes, and exports them as SVG or Mermaid: see
:doc:`diagrams`.

Who can use it
--------------

``auth`` is required. An admin panel is never public by accident. It takes what ``@app.page(auth=...)``
takes: :func:`~rational.access.role`, :func:`~rational.access.permission`, ``"required"`` (anyone
signed in), or a tuple of these that must all hold. It is checked on every page and every event, so a
role taken away stops working at once, even in a tab that was already open. See :doc:`signing-in` and
:mod:`rational.access`.

Deleting asks first, in the browser. Every change is logged with ``app.logging.record`` (see
:doc:`/running`): ``admin.added``, ``admin.saved`` and ``admin.deleted``, each with the model, the
row's key and the user who made it.

What it shows
-------------

By default the list shows every column, and the forms edit every column a form can edit: text, numbers
(``int``, ``float``, ``Decimal``), ``bool``, dates and times, and enums. The register options choose
otherwise:

``columns``
   The list's columns. The primary key is always one; it links to the row's page.
``fields``
   What the forms edit.
``readonly``
   Columns shown on a row's page but not editable.
``search``
   The text columns the search looks in. The search ignores case and takes ``%`` and ``_`` literally.
``label``
   The model's name in the panel (default: the class name).
``actions``
   Buttons beyond edit and delete: ``{"Approve": approve}``, each ``async def approve(row) -> str | None``.
   See the next section.

Some columns stay out unless you name them in one of these options: those whose name says *password*, *passwd*,
*secret*, *token*, *hash*, *salt*, *private*, *recovery*, *otp*, *credential* or *api key*. An admin should not see a
password hash, or overwrite it by accident.

The forms follow the columns. ``String(80)`` allows at most 80 characters, ``Text`` gets a text area,
a date gets a date picker and an enum a choice. A field left empty means ``NULL`` for a nullable
column, and the column's default for one that has a default. A checkbox cannot be left empty, so the form
to add a row starts it as the column's default says (``default=True``, ``server_default=sqlalchemy.true()``);
a default that a function works out is not known yet, and starts unticked. An auto-increment primary key is
filled in by the database. A row's key cannot be changed on its page. If the database refuses a change (say a
unique column already holds that value), the page says it was not saved, and the log says why.

A column's ``info={"label": "..."}`` names it in the panel. Otherwise its name is used, as in
"Created at" for ``created_at``.

Row actions
-----------

A review queue needs things that are not field edits: approve a draft, reject one, run an extraction
again, resend an invitation. Pass them to :meth:`~rational.admin.Admin.register`::

    async def approve(row):
        await publish(row)
        return f"Published as #{row.published_id}"

    admin.register(Draft, actions={"Approve": approve, "Reject": reject})

Each appears as a button on the row's page, and on the list once rows are selected, where it runs for every selected
row in turn (a row deleted while it runs is skipped). The action receives the row as the repository loaded it, may be
a plain ``def`` too, and returns an optional message the page shows; with none, the page says "Done.". The list says
only how many rows it ran on. The row's values are read again afterwards, so a form that stays open shows what the
action changed. Like everything else in the panel, an action runs under ``auth``, and it is logged as ``admin.action``
with the model, the row's key, the user and the action's name.

.. _page of your own:

Pages of your own
-----------------

A page of numbers or a review queue belongs next to the generated pages. ``@admin.page`` registers it in the
panel::

    async def waiting():
        return f"{await drafts.count()} wait"

    @admin.page("review", label="Review", summary=waiting)
    class Review(Page):
        def render(self):
            return admin.frame("Review", ReviewQueue(), here="review")

It is served at ``/admin/review``, with a tab in the panel's menu and a card on its home page.
:meth:`~rational.admin.Admin.frame` draws the page inside the panel, and ``here`` marks its tab.

* The panel's ``auth`` is checked on the page and on its events. A class that declares its own ``auth`` needs
  both: with ``auth = role("owner")``, an admin who is not an owner sees the tab and gets a 403.
* ``summary`` is a function, ``def`` or ``async def``, that returns the line of text on the card. It runs each
  time the home page opens. Leave it out for a card with the name alone.
* ``label`` defaults to the first argument, as words.
* The first argument is one part of a path. One that a model, another page or Diagrams already has raises
  ``ValueError``.

For a page further down, such as one draft of the queue, use ``app.page`` with the panel's rule, and the tab
stays marked::

    @app.page(f"{admin.path}/review/{{id}}", auth=admin.auth)
    class ReviewOne(Page):
        id: int

        def render(self):
            return admin.frame(f"Draft {self.id}", here="review")

Limits
------

* A model needs a primary key of one column: :meth:`~rational.admin.Admin.register` raises
  ``TypeError`` otherwise.
* JSON, binary and other columns a form cannot edit are shown, but only as text.
* Relationships are shown by their foreign key column. There is no picker for the related row yet.
* A row whose text key is ``new`` cannot be opened: ``/admin/<table>/new`` adds a row.

The other arguments: ``Admin(app, db, path="/admin", title="Back office", page_size=50, diagrams=False)``.
``db`` defaults to the app's database, ``title`` names the panel (default: "Admin", translated like every
other text of the panel, see :doc:`/i18n`), ``page_size`` is the rows per list page, and ``diagrams=False``
leaves out the Diagrams page.
