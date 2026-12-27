Routing: URLs, parameters, 404s and redirects
=============================================

This guide shows how a URL finds a page, how to read values from it, and what to do when there is
no page or the page has moved. Every example is in one runnable file, the repository's
``docs/howto/code/routing.py``, and the test suite runs it.

.. literalinclude:: code/routing.py
   :caption: routing.py
   :start-at: from enum import StrEnum
   :end-at: app = App(

A route is a path and a :class:`~rational.Page`
-----------------------------------------------

``@app.page("/about")`` serves the page class at that path, for ``GET`` requests. Two routes cannot
have the same path: the second ``@app.page`` raises ``TypeError`` when the app is created.

.. literalinclude:: code/routing.py
   :pyobject: About

Paths are case-sensitive and ``/about/`` is not ``/about``: a request for ``/about/`` is answered with a
redirect to ``/about``, unless a catch-all route (below) takes it first.

Path parameters
---------------

A ``{name}`` in the path becomes a value of the page. Declare it as an annotated attribute, like any
prop; the annotation is also its type, and the value is converted and checked before the page exists:

.. literalinclude:: code/routing.py
   :pyobject: Person

* ``/people/1`` shows the page with ``person_id == 1``.
* ``/people/abc`` and ``/people/0`` are answered with the framework's 404 page: ``abc`` is not an
  ``int``, and ``0`` breaks ``ge=1``. The page is never created, so your code never sees a bad value.
* A page that declares nothing for ``{person_id}`` fails when the app is created
  (``must declare path parameter(s) ... as annotated props``), so a typo cannot go unnoticed.

Any type Pydantic can read from text works: ``int``, ``float``, ``bool``, ``UUID``, ``date``, an
``Enum`` or a ``Literal``, with ``Annotated`` constraints. With an enum, only its values match:

.. literalinclude:: code/routing.py
   :pyobject: Latest

A path segment normally stops at the next ``/``. Write ``{name:path}`` to take the rest of the
URL, slashes included, for example for a file browser:

.. literalinclude:: code/routing.py
   :pyobject: FilePage

``/files/docs/guide/setup.txt`` gives ``where == "docs/guide/setup.txt"``. A parameter called ``{lang}``
that the page does not declare sets the page's language instead (``<html lang>``).

Order matters
-------------

Routes are tried in the order they were registered, and the first path that matches wins, even if the
type then fails. Register fixed paths before the parameter routes that would also match them:

.. literalinclude:: code/routing.py
   :pyobject: NewPerson

Had ``/people/{person_id}`` come first, ``/people/new`` would have gone to it, failed ``int`` and ended
as a 404.

Group routes with a router
--------------------------

A :class:`~rational.Router` records pages without importing the app, so a project's modules do not
need ``app.py`` (which would be a circular import). Give it a ``prefix`` and every path is relative to
it. Routers nest with ``include``, and the app includes the outermost one:

.. literalinclude:: code/routing.py
   :start-at: # Nested routers
   :end-at: app.include(help_pages)

This serves ``/help/v1``, and ``/help/v1/start`` with ``topic == "start"``. A router's ``"/"`` is the
prefix itself. See :doc:`/projects` for how a whole project is laid out.

Links and URLs
--------------

Write links as root-relative paths (``Link("About", href="/about")``). Behind a proxy that serves
the app under a sub-path (``--root-path``), the framework adds the prefix for you, so write them as
if the app were at ``/``. To build a URL from a page class and its parameters, which also
percent-encodes the values, use ``app.url_for``:

.. literalinclude:: code/routing.py
   :pyobject: Home

``app.url_for(Person, person_id=1)`` is ``/people/1``. A class registered at several paths needs
``_path="/people/{person_id}"`` to pick one. Inside a component, the app is ``self.context.app``.

By default every link is a full page load. ``App(client_nav=True)`` swaps the page in place instead
(see :doc:`/running`, "Client-side navigation").

When there is no page: 404
--------------------------

Three different things end in a 404, and they look different:

1. **No route matches.** The browser (a request that accepts HTML) gets a small "Page not found"
   page; anything else gets ``{"detail": "Not Found"}``.
2. **A route matches, but a parameter fails its type.** The framework's "Page not found" page,
   as above.
3. **Your code says so.** Raise :class:`~rational.NotFound` while the page mounts or renders, and the
   visitor gets a 404 page with your message. ``Person`` does this for a number nobody has:

   .. literalinclude:: code/routing.py
      :pyobject: Person.mount
      :dedent: 4

To design the 404 page yourself, register a catch-all last, so that it only gets what no other
page took, and give it ``status = 404`` so that search engines do not index it:

.. literalinclude:: code/routing.py
   :pyobject: NotFoundPage

The catch-all answers paths that no route matches, not values that failed a type: ``/golf/latest``
still gets the framework's 404 page, because ``/{section}/latest`` matched it. Put it after
everything else, including routers and ``app.service`` classes, and remember that it matches
everything, so it also answers ``GET`` requests to unknown paths under ``/api``. A page that exists but has no content (a deleted
product) can set ``self.status = 404`` or ``410`` in ``mount()`` and still render its own explanation.

Redirects
---------

Raise ``redirect(url)`` while a page mounts or renders, or in an event handler, to send the browser
elsewhere. A page load answers ``303 See Other``; an event makes the runtime navigate:

.. literalinclude:: code/routing.py
   :pyobject: GoHome

For a permanent move, which search engines follow, raise ``Redirect`` with the status:

.. literalinclude:: code/routing.py
   :pyobject: OldAbout

After an event, ``self.navigate("/path")`` does the same and takes only paths on this site.

**Sign-in redirects.** A page with ``auth="required"`` sends anonymous visitors to
``App(login_path="/login")`` as ``/login?next=/members`` (without ``login_path`` they get a 401
page). The login page reads ``next`` when it mounts, because an event handler's request is the
event, not the page. It must never send visitors to a ``next`` it has not checked, or a crafted
link would redirect them to another site: :func:`~rational.local_path` keeps paths on this site and
falls back to the default for anything else (``//evil.example``, ``https://...``):

.. literalinclude:: code/routing.py
   :pyobject: Login

:doc:`signin` builds the whole flow.

State kept in the URL
---------------------

Use the **path** for *which thing* a page shows (``/people/1``) and the **query string** for *how*
it shows it: a search, a filter, a page number. ``State(query="q")`` keeps a ``str``, ``int``,
``float`` or ``bool`` in the URL:

.. literalinclude:: code/routing.py
   :pyobject: Search

* ``/search?q=tea&page=2`` starts the page with ``q == "tea"`` and ``page == 2``. A value that does
  not convert (``?page=x``) is ignored and the default is used.
* Each change replaces the address in the browser's bar, without adding a history entry, and a state
  that is back at its default leaves its parameter out. So the URL can be shared, bookmarked and
  reloaded.
* It works in server components and pages, not in client components, and not with
  ``scope="session"`` or ``factory=``.
* Any other query parameter is in ``self.context.request.query_params`` while the page mounts.

Static export
-------------

``python app.py --export site/`` writes a page for each URL it can list. A route with parameters
needs ``paths=`` (a list, or a function returning one — ``async def`` included) saying which
values to write:

.. literalinclude:: code/routing.py
   :pyobject: Doc

``/docs/{slug}.html`` keeps its ``.html`` name in the export. See :doc:`/running`, "Static export".

Next
----

* :doc:`signin` protects pages with ``auth="required"``.
* :doc:`/running` covers sub-paths behind a proxy, and client-side navigation.
