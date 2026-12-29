The command line
================

Rational Web has two entry points that share one set of flags:

* ``python app.py [flags]``: your file calls ``app.run()``, which reads the flags.
* ``python -m rational <target> [flags]``, or ``rational <target> [flags]`` once the package is
  installed: runs an app you name, without a ``run()`` call in it.

Two more commands do other work: ``rational new`` writes a project, and ``rational db`` runs database
migrations. Every flag on this page is in ``rational/cli.py``; ``python app.py --help`` prints the same list.

Running an app
--------------

.. code-block:: console

   $ python app.py --dev
   $ python app.py --prod --port 8080
   $ python -m rational app.py --prod          # the same app, started from outside
   $ python -m rational shop.web:app --prod    # a module and the name of the app in it

Without a mode, ``--dev`` runs, unless the environment says ``RATIONAL_ENV=production`` (or ``prod``), in
which case ``--prod`` does. :doc:`running` says what each mode does and how to deploy it.

The flags
~~~~~~~~~

==========================  ============================================================================
``--dev``                   Development: hot reload, live browser reload, readable errors. The default.
``--prod``                  Production: no debug output, proxy headers trusted from ``FORWARDED_ALLOW_IPS``,
                            no ``server`` header. ``--dev`` and ``--prod`` exclude each other.
``--host HOST``             The address to listen on. Default: ``127.0.0.1`` in ``--dev``; ``$HOST``, or
                            ``0.0.0.0`` if that is not set, in ``--prod``.
``--port PORT``             The port. Default: ``$PORT``, or ``8000``.
``--workers N``             The number of server processes. Used by ``--prod`` only; default ``1``.
                            More than one needs sticky sessions or page snapshots (see below).
``--root-path PREFIX``      The URL prefix when a proxy serves the app under a sub-path, such as
                            ``/my-app``. Also used by ``--export``.
``--no-reload``             ``--dev`` only: do not restart when a ``.py`` file changes.
``--log-level LEVEL``       The log level of uvicorn, the server underneath. Default: ``info``.
``--app-dir DIR``           ``python -m rational`` only: the folder to import the app from. Default: the
                            current folder.
``--export DIR``            Do not serve. Write the app's static pages to ``DIR`` instead (see below).
``--relative``              With ``--export``: link assets relative to each page.
``--no-404``                With ``--export``: write no ``404.html``.
``--diagrams DIR``          Do not serve. Write the app's ERD and UML diagrams to ``DIR``, as Mermaid and SVG
                            (see :doc:`batteries/diagrams`).
``--diagram-kinds KINDS``   With ``--diagrams``: what the UML shows, comma-separated, among ``pages``,
                            ``components`` and ``services``. Default: all three.
``--diagram-only PATTERN``  With ``--diagrams``: draw only the tables and classes whose name matches, such as
                            ``Poll*``. Repeat for more patterns.
``--diagram-skip PATTERN``  With ``--diagrams``: leave out the tables and classes whose name matches.
``-h``, ``--help``          Print the flags and stop.
==========================  ============================================================================

The environment
~~~~~~~~~~~~~~~

``RATIONAL_ENV``
   ``production`` or ``prod`` makes ``--prod`` the default mode. Any other value, or none, leaves ``--dev``.
``PORT``
   The port when ``--port`` is not given, in both modes.
``HOST``
   The address when ``--host`` is not given. ``--prod`` reads it; ``--dev`` always listens on ``127.0.0.1``
   unless you pass ``--host``.
``FORWARDED_ALLOW_IPS``
   ``--prod`` only: the addresses of the proxies whose ``X-Forwarded-*`` headers are believed. Default:
   ``127.0.0.1``. Set it to the address of a proxy that runs on another machine, or every visitor seems to come
   from the proxy. The proxy must replace the ``X-Forwarded-For`` a visitor sends, not add to it, if you set
   this to ``*`` (:doc:`howto/proxy`).

``RATIONAL_SECRET_KEY`` and ``RATIONAL_OLD_SECRET_KEYS`` are read by the app, not by the command line:
see :doc:`/batteries/secrets-and-cookies`.

Development mode
~~~~~~~~~~~~~~~~

``--dev`` runs the app in a child process and restarts it when a ``.py`` file in the app's folder changes.
This needs a name uvicorn can import again, so it works when the app is a variable at the top of the file you
run (``app = App()``), or when you start it with ``python -m rational``. In any other case, and with
``--no-reload``, the banner says ``hot reload off`` and why. If the app cannot be imported at all, ``python -m rational`` keeps a server up that shows the
error, and, if you named a ``.py`` file, reloads when you fix it; ``--prod`` raises the error instead.

**The page keeps its state.** After a restart the browser reloads the page by itself, and it comes back as
you left it, with the new code: you are still signed in, the page's state is put back (the counter you
clicked, the filter you set, what a form holds in ``State``), and client components keep the state they
had in the browser. A value the new code no longer fits (a renamed state, or one that now holds another
type) starts from its default instead. What is put back is what a page snapshot holds: JSON data, without
``State(..., snapshot=False)`` and components with ``resumable = False``.

For that, while the supervisor runs, the app keeps its sessions, its page snapshots and its made-up secret
key in a small SQLite file in the system's temporary folder, deleted when the supervisor stops. What the
app configures itself (``session_store=``, ``page_snapshots=``, ``secret_key=``) is used instead; with an
in-memory session store of its own, a restart signs you out as before. Nothing is kept with
``--no-reload``, where nothing restarts.

A ``--dev`` server on an address other than ``127.0.0.1`` or ``localhost`` prints a warning: it shows
tracebacks and source code to anyone who can reach it.

Devtools
^^^^^^^^

In ``--dev``, every page has a **Rational** button in its bottom-left corner. It opens a panel, which ``⇆`` moves
to the other side of the window. A page with events has all three tabs, and one without has the last:

* **Components**: the page's component tree as the server holds it. For each component: its class and
  where it is defined (``app/views/cart.py:12``), its props, its state and its event handlers. Client
  components also show the state they hold in the browser right now. Hover over a component to outline it
  on the page. Values that are not JSON data are shown as their ``repr()``; looking reads state without
  changing anything, so state no render has read yet shows as ``(not read yet)``.
* **Updates**: the newest 100 updates, each with the event and the method it ran
  (``click → Cart.add``), its payload, how long the round trip took, and every patch it sent (which
  component, a fine-grained edit or a morph, and its content). Updates the server pushed (background
  tasks, other tabs) are listed too. Changed components flash on the page while the panel is open.
* **Style**: the style builder, below.

The panel reads ``/_rational/dev/inspect``, which exists only in debug mode and answers for a page view's
id, which only the browser showing that page knows. Its requests are left out of the request log, like the
live-reload checks.

.. _style-builder:

The style builder
^^^^^^^^^^^^^^^^^

The **Style** tab changes an element on the page and writes the Python code of its :class:`~rational.Style`:

.. figure:: _static/style-builder.png
   :alt: A page with two cards, and the devtools panel at its right with the tab Style open. The button "Buy" was picked.
      In the panel, "lg" is chosen for padding and green for background, and the button on the page is large and green.
      At the bottom of the panel is the code, Style(padding="lg", background="success"), with a button Copy.
   :width: 100%

   The button *Buy*, with more padding and another background. The code is at the bottom of the panel.

1. Press *Pick an element* and click one, a disabled button too. The arrows go from it to the element around it, in
   it, before it and after it, so the keyboard is enough.
2. Change its options. They have the names, the tokens and the colours of ``Style`` and of the app's theme, and start
   with what the element has already. The page shows each change at once, and ``×`` takes one back.
3. The menu *Always* chooses when the options apply: in a state such as ``hover``, or from a width of the window or of the
   container on. The page then looks as if this were the case.
4. *Save* writes the code, such as ``Style(padding="lg", hover=Style(background="success"))``, with a button that copies
   it. Put it in your file as the ``style=`` of the element or component.

The code has only what you changed, because a component merges the ``style=`` it is given into its own. For an
element of ``h()`` that has a style, *the whole style* writes all of it, to replace the old one. The builder does not write
to your files. The list of saved styles stays in the browser's tab, also when the app reloads with the new code.

It reads ``/_rational/dev/style``, which exists only in debug mode.

Production mode
~~~~~~~~~~~~~~~

``--workers`` starts that many processes. Page views live in the memory of one process, so with more than one,
give the app sticky sessions at the load balancer or ``App(page_snapshots=...)``: the banner reminds you when
it has no page snapshots. See :doc:`/howto/workers`. Several workers need an app that can be imported again by name: use
``python app.py`` with ``app`` defined in that file, or ``python -m rational module:app --prod``. Otherwise
the command stops with a message saying so.

When the server stops, open connections get 30 seconds in ``--prod`` and 1 second in ``--dev``
(see :doc:`running`).

What ``app.run()`` accepts
--------------------------

.. code-block:: python

   app.run()                        # the flags of sys.argv
   app.run(["--prod"])              # the flags you give, in a list
   app.run(mode="prod", port=9000)  # keywords win over the flags

``run(argv=None, **overrides)`` parses ``argv`` (default ``sys.argv[1:]``) with the flags above. A keyword
named like a flag beats that flag: ``mode`` (``"dev"`` or ``"prod"``), ``host``, ``port``, ``workers``,
``root_path``, ``log_level`` and the others, with ``_`` for ``-``. Any other keyword goes to ``uvicorn.run``,
such as ``timeout_graceful_shutdown=60``, and wins over what the framework would choose, such as
``proxy_headers`` in ``--prod``.

With hot reload, the app runs in a child process, which gets the uvicorn keywords as JSON. A value JSON cannot
carry (an object, such as an ``ssl.SSLContext``) turns hot reload off, and the banner names the keyword.

Starting an app by name
-----------------------

``python -m rational TARGET`` takes either a path that ends in ``.py`` or ``module:name``. A path is imported
from its own folder, and the first ``App`` in it is used. ``module:name`` is imported from the current folder, or
from ``--app-dir``; without ``:name`` the first ``App`` in the module is used. If there is none, the command
stops with ``no rational.App instance found``.

Run with no target, or with a flag first, it prints a usage message and stops: the flags come after the target.
``python -m rational --help`` prints the usage and the flags.

Writing a static site
---------------------

.. code-block:: console

   $ python app.py --export dist
   $ python app.py --export dist --root-path /my-repo --relative

``--export DIR`` writes each static page of the app to ``DIR`` as plain HTML, with the assets it needs, and does
not start a server. It prints a line for every page it wrote or skipped (with the reason: a page with server
events needs a live server) and ends with the number written. The exit code is 1 if no page was written.
``--root-path`` prefixes the app's own links, for a site that lives under a sub-path such as a GitHub project
page; ``--relative`` makes them relative instead, so the files also work from disk. :ref:`static-export` says
which pages can be exported.

``rational new``
----------------

.. code-block:: console

   $ rational new shop

Creates the folder ``shop/`` with a runnable project: ``app.py``, a page on a ``Router``, a test,
``requirements.txt`` and a README, and prints the three commands that start it. It takes one argument, the
project name: a letter, then letters, digits, ``-`` or ``_``. It stops with a message if the folder exists and
is not empty. The :doc:`tutorial/06-project-structure` chapter explains the layout.

``rational db``
---------------

Migrations with Alembic, on the database of your app. ``pip install "rational[migrations]"`` first.

.. code-block:: console

   $ rational db init
   $ rational db revision app.py -m "add users" --autogenerate
   $ rational db upgrade app.py
   $ rational db downgrade app.py -1
   $ rational db current app.py
   $ rational db history app.py

``rational db ACTION [TARGET] [REVISION] [options]``:

``ACTION``
   ``init``, ``revision``, ``upgrade``, ``downgrade``, ``current`` or ``history``. ``init`` creates the
   migrations folder and needs no app.
``TARGET``
   The app, as for ``rational``: a ``.py`` file or ``module:name``. Default: ``app.py``.
``REVISION``
   For ``upgrade``, the revision to go to (default ``head``); for ``downgrade``, the revision to go back to
   (default ``-1``, one step back).
``-m MESSAGE``, ``--message MESSAGE``
   ``revision`` only, and required there: the revision's name.
``--autogenerate``
   ``revision`` only: write the changes between your models and the database. Review the file before you
   apply it.
``--directory DIR``
   The migrations folder. Default: ``migrations``.
``--app-dir DIR``
   The folder to import the app from, as for ``rational``.

The app must have a database (``App(database=...)``). The ``Database`` should be given your base's metadata
(``Database(url, metadata=Base.metadata)``), or ``--autogenerate`` refuses to run. :ref:`migrations` in the
services guide has the whole workflow.
