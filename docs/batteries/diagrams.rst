Diagrams: ERD and UML from your code
====================================

Rational draws two diagrams of your app from the code itself, so they never fall behind it:

* an **entity-relationship diagram** (ERD) of the database tables: their columns, keys and the foreign keys
  between them;
* a **UML class diagram** of your pages (with their routes), the components they use and your services (with
  their endpoints), each with its props, state and methods.

Each comes as `Mermaid <https://mermaid.js.org>`_ text, which GitHub, GitLab and most documentation tools draw,
or as an SVG drawn by Rational itself, in pure Python. Nothing to install: no Graphviz, no Node, no network.

From the command line
---------------------

.. code-block:: console

   $ python app.py --diagrams docs/diagrams
     wrote  docs/diagrams/erd.mmd
     wrote  docs/diagrams/erd.svg
     wrote  docs/diagrams/uml.mmd
     wrote  docs/diagrams/uml.svg

The app is not served. The ERD is skipped if the app has no tables. Choose what to draw:

.. code-block:: console

   $ python app.py --diagrams out --diagram-kinds pages,services
   $ python app.py --diagrams out --diagram-only "Poll*" --diagram-only users
   $ python app.py --diagrams out --diagram-skip "audit_*" --diagram-skip "*Test*"

``--diagram-kinds`` is what the UML shows, among ``pages``, ``components`` and ``services`` (default: all
three). ``--diagram-only`` and ``--diagram-skip`` take shell-style patterns, matched without case against
table names in the ERD and class names in the UML. Repeat them for more patterns. The exit code is 2 for an
unknown kind.

A standalone SVG has a background and is light or dark with the viewer's system, so it reads well in a
README on GitHub in either theme.

In the admin panel
------------------

An :doc:`admin panel <admin>` has a *Diagrams* page at ``/admin/diagrams``, behind the panel's ``auth``
like every other page of it. It shows the ERD of the database's tables and of every model registered,
with a checkbox per table, or the UML, with a checkbox per kind and a field for name patterns (``Poll*,
Home``). The drawing follows the page's theme, light or dark. *Export SVG* and *Export Mermaid* download
what the page shows, filters included, and the Mermaid text is on the page too, to copy.

``Admin(app, auth=..., diagrams=False)`` leaves the page out. With the page in, a table named ``diagrams``
cannot be registered, since its pages would have the same address.

From Python
-----------

.. code-block:: python

   from pathlib import Path

   from rational.diagrams import erd, uml, write_diagrams

   Path("erd.svg").write_text(erd(app).svg(), encoding="utf-8")
   Path("uml.mmd").write_text(uml(app, kinds={"pages", "services"}, exclude=["*Test*"]).mermaid())
   write_diagrams(app, "docs/diagrams", include=["Poll*"])   # what --diagrams does

:func:`~rational.diagrams.erd` takes an app, a :class:`~rational.backend.database.Database`, a ``MetaData``,
a declarative base or model, or a list of them. :func:`~rational.diagrams.uml` takes the app, plus ``kinds``,
``include``, ``exclude``, and ``framework=True`` to also draw the framework's own classes, such as the admin
panel's pages. Both return a :class:`~rational.diagrams.Diagram` of boxes and lines, which you can also read
or change before drawing it. ``svg(background=False)`` draws it in the surrounding text colour, for a page.

What the diagrams show
----------------------

In the ERD, ``PK`` marks the primary key, ``FK`` a foreign key and ``UK`` a unique column. A line goes from a
table to each table its foreign keys point to, labelled with the column: crow's feet on the many side, a bar
for "exactly one" or a circle for "maybe one" (a nullable foreign key) on the other. A table may point to
itself.

In the UML, ``+`` marks a prop, ``-`` a piece of state, and the methods follow, with their arguments and return
types as written. Methods every page or component has from the framework, such as ``render``, are left out.
A page lists its routes and a service its endpoints (``GET /api/polls/get``). A hollow triangle points to a
base class, and a dashed arrow means *uses*: the class names the other in its code, as a page that renders a
component or calls a service.

The UML shows the components defined next to your pages and services, and those they name, in turn. A
component no page or service names, in a module of its own, is not shown.
