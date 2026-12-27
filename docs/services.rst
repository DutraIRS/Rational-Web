Services, the API and databases
===============================

Services
--------

A :class:`~rational.backend.Service` groups server operations. It is bound to the current
request context (``self.user``, ``self.session``, ``self.db``).

.. code-block:: python

   from rational.backend import Service, remote

   @app.service
   class TodoService(Service):
       @remote(method="GET", auth="required")
       async def list_todos(self) -> list[TodoOut]: ...

       @remote(auth="required")
       async def add(self, title: str) -> TodoOut: ...

       async def _owned(self, session, todo_id: int) -> Todo: ...   # not exposed

Components call services **in-process**::

   todos = await self.use(TodoService).list_todos()

.. warning::

   An in-process call is plain Python: ``auth="required"`` and ``@limit`` are applied where a request
   arrives (the HTTP endpoint, and a client component's ``self.remote(...)``), not by calling the
   method. Put ``auth="required"`` on the page that calls the service, and call ``self.require_user()``
   at the top of every method that must never run for an anonymous caller. See :doc:`howto/signin`.

The JSON API
------------

Only ``@remote`` methods are reachable over HTTP, at
``{api_prefix}/{service}/{method}`` — ``/api/todo/list-todos`` and ``/api/todo/add``
above. Rational generates a Pydantic body model from the parameters, uses the return
annotation as the response model, and publishes everything in OpenAPI at ``/api/docs``.

* ``auth="required"`` rejects anonymous callers with 401.
* Requests other than ``GET`` that carry a session cookie must send the ``X-RW-CSRF`` header.
* Raise :class:`~rational.RemoteError` (or ``NotFound``, ``Forbidden``) for a user-facing
  error; any other exception becomes a generic 500 and is logged.
* ``GET`` is for safe, idempotent reads only. Its arguments travel in the query string: a list repeats its
  name (``?ids=1&ids=2``), and ``None`` is left out, so give an argument that may be ``None`` that default.
* The return annotation decides what leaves the server: ``-> UserOut`` sends the fields of ``UserOut``, whatever
  else the object holds. Every ``@remote`` method needs one, or the app does not start: ``-> None`` sends nothing,
  and ``-> Any`` sends everything in the object, a password hash included.
* A ``GET`` method answers ``HEAD`` too, which runs it and leaves the body out.
* Answers are ``Cache-Control: no-store``. A ``GET`` that may be cached says so:
  ``@remote(method="GET", cache_control="public, max-age=60")``. A method with ``auth`` is always
  ``private``, whatever it declares.

From custom browser code on an interactive page, ``rational.call`` sends the session's CSRF token
for you and throws on an error response (the parsed body is on ``error.response``)::

    await rational.call("todo", "add", {title: "Write docs"})          // POST /api/todo/add
    await rational.call("todo", "search", {q: "docs"}, {verb: "GET"})  // GET /api/todo/search?q=docs
    await rational.call(null, null, {id: 1}, {path: "/api/custom"})    // a @remote with path=...

Swagger UI
----------

Every app with services has interactive API documentation at ``/api/docs`` (the OpenAPI schema
is at ``/api/openapi.json``). Services appear as sections, named after the class without
``Service``, and their docstrings become descriptions. Requests sent from Swagger UI carry your
session cookie *and* its CSRF token, so "Try it out" works while you are signed in.

Set the API's title, description and version on the app, and turn the documentation off if you
don't want it public:

.. code-block:: python

   app = App(title="Shop", description="Catalog and orders.", version="1.2.0")
   app = App(api_docs=False)      # no /api/docs, no /api/openapi.json
   app = App(api_prefix="/v1")    # /v1/todo/add, /v1/docs

Errors users can fix
--------------------

``raise FieldError("email", "This email is already registered")`` from a service or handler
reports a problem with one form field. The browser shows the message under that field, exactly
like a validation error, and the API answers ``422`` with ``{"field", "message"}`` details.
``FieldError({"password": "...", "confirm": "..."})`` reports several fields at once.

Authentication
--------------

By default the authenticated principal is whatever you store with
``session.login(user)`` (which also rotates the session id). Replace it with your own::

   @app.authenticate
   async def current_user(ctx):
       token = ctx.request.headers.get("authorization")
       return await lookup(token)

Pages can require it: ``@app.page("/admin", auth="required")``, with
``App(login_path="/login")`` to redirect instead of answering 401.

Raw endpoints
-------------

``@remote`` routes speak JSON to this app's own browser, so they check the CSRF token and refuse
other media types. For callers that are not that browser — a mail client's one-click
unsubscribe (RFC 8058, ``POST`` with a form-encoded body, no cookies, no headers), another
service's webhook — :meth:`~rational.App.endpoint` registers a plain HTTP endpoint::

   @app.endpoint("/email/unsubscribe", methods=["POST"], csrf=False)
   async def one_click(context) -> Response:
       ...  # verify the signed token in the query, mark the address unsubscribed
       return Response(status_code=200)

The handler receives the request's ``Context`` (``context.request`` is the Starlette request)
and returns a ``Response``; a ``def`` handler runs in a worker thread. ``@limit``, ``@timeout`` and
``Limits(handler_timeout=...)`` apply as they do to ``@remote``, and what the handler puts in
``context.session`` is saved; requests of one session run one at a time. The app's ``on_error``
hooks hear of a raising handler (as ``kind="endpoint"``) and the answer is a 500;
``redirect(...)`` and the other Rational errors become their own status and headers; the session
is persisted before the answer goes out. With ``csrf=False`` there is no cross-site check at all:
authenticating the caller is the handler's job (a signed token in the URL, a verified webhook
signature). With ``csrf=True`` (the default) a request that is not a ``GET`` must pass the same check
``@remote`` does — minus the JSON-only rule, since an endpoint is exactly for callers that send something
else. ``methods=`` is one or more HTTP verbs. A ``HEAD`` request runs the handler
only if you list it, since a mail scanner may send one to every link. ``rational.stripe`` registers its checkout and
webhook routes this way.

Databases
---------

SQLAlchemy stays the source of truth for ORM semantics; Rational only creates the engine
and hands out sessions.

.. code-block:: python

   app = App(database="sqlite+aiosqlite:///app.db")   # or "postgresql+asyncpg://..."

   async with app.db.transaction() as session:   # commits, or rolls back on error
       session.add(Todo(title="x"))

   async with app.db.session() as session:       # commit explicitly
       ...

``rational.backend.Model`` is an optional declarative base; any base works.
``await app.db.create_all(Base)`` is a development convenience — use migrations
in production (below). Prefer explicit loading (``selectinload``) to avoid N+1 queries and lazy
loads outside a session.

.. _migrations:

Migrations
----------

``pip install "rational[migrations]"`` adds Alembic, wired to your app so there is no ``alembic.ini``.
Pass your base's metadata (``Database(url, metadata=Base.metadata)``; it defaults to
``rational.backend.Model.metadata``), then:

.. code-block:: console

   python -m rational db init app.py                                  # creates ./migrations
   python -m rational db revision app.py -m "add users" --autogenerate
   python -m rational db upgrade app.py                               # to head, or a revision
   python -m rational db downgrade app.py -1
   python -m rational db current app.py
   python -m rational db history app.py

Review the generated revision before applying it. Migrations run on their own short-lived engine, and
SQLite uses batch mode so column changes work. To migrate at startup, call
``await app.db.upgrade()`` from an ``on_startup`` hook (use a single process or a lock when several
workers start at once).
