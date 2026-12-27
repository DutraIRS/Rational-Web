Running and deploying
=====================

Every app is started the same way:

.. code-block:: python

   if __name__ == "__main__":
       app.run()

Development
-----------

.. code-block:: console

   $ python app.py --dev

* **Hot reload** — a small supervisor restarts the app when a ``*.py`` file changes
  (``watchfiles`` if installed, otherwise polling). It works the same on Windows, macOS
  and Linux.
* **Live browser reload** — open pages reload themselves after each restart.
* **Readable errors** — a failing page shows the exception, the line of *your* code with
  context, a hint for common mistakes and the full traceback. Errors in event handlers
  appear as an in-page overlay.
* Binds to ``127.0.0.1``. Never expose dev mode: it shows source code.

``--dev`` is the default when no mode is given, unless ``RATIONAL_ENV=production``.

Production
----------

This page is about the program itself. To put it online on AWS, Azure or Google Cloud, step by step, see
:doc:`deploy/index`.

.. code-block:: console

   $ python app.py --prod
   $ PORT=8080 python app.py --prod --workers 1

One origin serves everything:

==================  ==========================================
``/``…              your pages
``/api/…``          ``@remote`` services, OpenAPI at ``/api/docs``
``/_rational/…``    runtime script, theme CSS (immutable, cache forever), events
==================  ==========================================

Production mode disables debug output, binds to ``$HOST`` (default ``0.0.0.0``) and
``$PORT`` (default 8000), trusts ``X-Forwarded-*`` from ``$FORWARDED_ALLOW_IPS``
(default ``127.0.0.1``) and hides the ``server`` header. Use ``--root-path /prefix``
when a proxy serves the app under a sub-path. Root-relative URLs in your pages (``href="/about"``,
``src="/static/logo.svg"``, the favicon) then get the prefix too, so write them as if the app were at
``/``; absolute, protocol-relative, relative and fragment URLs, and ones that already start with the
prefix, are left as they are. The same holds when the app is mounted inside another ASGI app.

Spell file names in URLs exactly as on disk. Windows and macOS ignore capitals, so
``/static/Logo.svg`` serves ``logo.svg`` while you develop, but a Linux server answers 404. ``--dev``
logs a warning the first time a URL under ``app.static`` is spelled differently from its file.

.. important::

   Page views (component state) live in process memory unless you enable resumable pages
   (below). Otherwise run one worker per container, or use sticky sessions when you run several
   (``--workers N`` prints a reminder without page snapshots).

Probes for a load balancer or an orchestrator, and Prometheus metrics, are described in
:doc:`health-and-metrics`; keeping results in memory or Redis, in :doc:`caching`.

Stopping
--------

When the server is told to stop (Ctrl+C, ``kill``, ``systemctl stop``, ``docker stop``), the app ends
its pages' live update streams at once and refuses new ones; browsers reconnect by themselves to the
next process. Other open requests get 30 seconds to finish (1 in ``--dev``):
``app.run(timeout_graceful_shutdown=60)`` changes that. Then the app unmounts the pages it holds, gives
background work a few seconds, and runs your ``on_shutdown`` hooks. Expired pages and sessions are let
go of once a minute while the app runs.

The streams end from a handler for SIGINT and SIGTERM that the app adds in front of the server's own
while it runs, in the main thread; the server then shuts down as it always does (checked with uvicorn
and with gunicorn's uvicorn worker).

Sessions across workers and restarts
------------------------------------

By default sessions live in process memory too, so a restart logs everyone out. Give the app a
persistent store and logins, CSRF tokens and API calls work on any worker and survive restarts::

    from rational import App, PersistentSessionStore, RedisSessionDriver

    app = App(session_store=PersistentSessionStore(RedisSessionDriver(url="redis://localhost:6379/0")))

Install the client with ``pip install "rational[redis]"``. Each driver opens at most 50 connections to Redis from each
worker, and a request waits up to 20 seconds for a free one; ``redis://localhost:6379/0?max_connections=100`` changes
that. Already running Postgres and no Redis? Keep sessions in the database instead (``pip install "rational[db]"
asyncpg``); the table is created on first use::

    from rational import SQLSessionDriver

    app = App(session_store=PersistentSessionStore(SQLSessionDriver("postgresql+asyncpg://...")))

Each request reads its session from the store (one round trip) and writes it back only if it
changed. A change or logout on one worker is seen by
the others. What is stored is JSON: the CSRF token and ``session.data`` including the signed-in user,
so keep session values JSON-compatible (or pass ``serialize=`` and ``deserialize=``). It is never
pickled, because a shared store is a trust boundary. Match ``ttl=`` to ``App(session_ttl=...)``.

Two workers can change the same session at the same time (two tabs, say). Every write is a
compare-and-swap, so neither overwrites the other blindly: the second writer reads the record again,
keeps the keys it changed, takes every other key from the stored record and retries. When both
change the *same* key, the last write wins. Assign values rather than mutating them in place
(``session["cart"] = [*cart, item]``), because in-place changes are not detected.

Logging in or out gives the session a new id. The old record is deleted at once, and a worker
still holding the old id finds it gone and drops it instead of writing it back, so a signed-out
session cannot come back. JSON-compatible ``State(scope="session")`` values travel with the
session; anything else stays worker-local. Open pages are worker-local too unless you enable
resumable pages (next section). Any other backend only has to implement
:class:`~rational.stores.KeyValueStore`: six async methods, ``get``, ``set``, ``cas`` (an atomic
compare-and-swap), ``touch``, ``delete`` and ``close`` (the app calls it when it stops). The same store
can also hold page snapshots, rate limits and the once-only marks of sign-in links.

Resumable pages
---------------

A page view normally lives in the memory of one process, so a restart, an eviction or a different
worker answering means "This page expired" and a reload. Give the app a snapshot driver and the page
is rebuilt on demand instead::

    from rational import App, PersistentSessionStore, RedisSessionDriver

    driver = RedisSessionDriver(url="redis://localhost:6379/0")
    app = App(session_store=PersistentSessionStore(driver), page_snapshots=driver)

After every event (and after every pushed batch) the JSON-compatible part of the page's state is
saved. When an event or stream arrives for an unknown page id, the server finds the route, renders it
again, runs ``mount()`` again and restores the saved state before each component's first render, so
the handler ids in the browser still match. They also match after a deploy: an id names the function, not its line.
This means:

* ``component`` and ``page`` scope values that survive a JSON round trip (numbers, strings, booleans,
  ``None``, lists and dicts of those) are restored; other values fall back to their defaults.
* ``mount()`` and background tasks run again, so keep them idempotent. ``Suspense`` content is loaded again.
* Only the path parameters of the route are restored, not the query string.
* Rebuilding checks that the browser's session owns the snapshot.
* Each event pays one extra read and write to the driver.
* Events may reach any worker. A worker whose copy of the page is older than the browser's (because
  another worker handled the latest events) rebuilds it from the snapshot. Sticky routing is still
  faster, since it avoids those rebuilds. If two workers handle events for the same page at the
  same moment, the snapshot is a compare-and-swap: one event wins, and the other is answered with a
  reload.
* Pushes cross workers only for session data (next section). A push stream still talks to the one
  process that holds it, so background-task pushes made by a different worker than the one holding the
  stream are not forwarded. Use sticky routing if you rely on those.

Live sessions across workers
----------------------------

With ``App(live_session=True)``, tabs of one browser update each other, but only if the same worker
serves them. Give the app a bus and a persistent session store and a change saved by one worker wakes
the pages held by the others::

    from rational import App, PersistentSessionStore, RedisBus, RedisSessionDriver

    driver = RedisSessionDriver(url=REDIS_URL)
    app = App(
        live_session=True,
        session_store=PersistentSessionStore(driver),
        page_snapshots=driver,
        bus=RedisBus(url=REDIS_URL),
    )

Each save publishes a hash of the session id (never the id itself) on one shared channel
(``rational:sessions``); a worker that shows
that session's data merges the newer record in, which marks its pages dirty and pushes. Each worker
holds a single subscription, however many sessions it serves. Delivery is best effort and at most
once, so a missed message only delays the update to the page's next event. ``app.bus`` is also yours
for other channels (``await app.bus.publish(channel, text)`` and
``await app.bus.subscribe(channel, callback)``). The bus reconnects by itself after losing Redis.
CI runs the Redis bus and driver against a live server, with the SQL drivers against real Postgres.

No Redis? ``PostgresBus`` carries the same messages over PostgreSQL ``LISTEN``/``NOTIFY``, so that
several workers need only the database (``pip install "rational[postgres]"``)::

    from rational import PostgresBus

    app = App(live_session=True, session_store=PersistentSessionStore(driver), bus=PostgresBus(DATABASE_URL))

It takes a DSN, or an ``asyncpg`` pool you already have (one connection of it listens, so the pool
needs at least two). A message of any size up to 16 MiB arrives whole, although one notification
holds less than 8,000 bytes: larger messages travel in pieces. If the connection is lost, the bus
connects again with a growing delay and issues ``LISTEN`` again. Messages sent while it was away are
missed, as they are with Redis pub/sub, which keeps nothing for a client that is not there.

Client-side navigation
----------------------

By default every link is a full page load. ``App(client_nav=True)`` makes same-origin links swap
the page in place instead, with no reload and no flash::

    app = App(client_nav=True)

The browser fetches the next page's HTML, swaps the body, title, description and page styles,
updates the address bar and history, and moves focus to the first ``<main>`` or ``<h1>``.
Back and forward work. ``self.navigate(url)`` and ``raise redirect(url)`` navigate the same way.

Things that still do a normal load: links with ``target``, ``download``, ``rel="external"`` or
``data-rw-reload``, modified clicks (Ctrl, Shift, Alt, Cmd), other origins, and any response that
is not a Rational page. If a client-side navigation fails for any reason, the browser falls back
to a normal load. Two caveats:

* Scripts inside a page body are not re-run on navigation; put shared scripts in the layout's
  ``<head>`` or use ``window.rational``.
* The browser fires ``rw:navigating`` and ``rw:navigated`` events on ``document`` for analytics.

The old page's server-side view and background tasks stop when its stream closes and the page
expires. Static export ignores ``client_nav``.

.. _view-transitions:

View transitions
~~~~~~~~~~~~~~~~

``App(view_transitions=True)`` animates the change from one page to the next with the browser's view
transitions: by default, the old page fades into the new one. It works on two paths:

* With ``client_nav``, the swap runs inside ``document.startViewTransition()``, in browsers that have it.
* On full page loads, the theme adds ``@view-transition { navigation: auto; }``, which browsers that support
  cross-document transitions follow. Others load the page as usual.

Give an element a ``view-transition-name`` (``Style(raw={"view-transition-name": "hero"})``) on both pages to
animate it from its old place to its new one.

.. _static-export:

Static export
-------------

A site made of static pages does not need a running server. Export it as plain HTML files
and host them anywhere (GitHub Pages, Netlify, S3, a CDN)::

   $ python app.py --export site/
   $ python app.py --export site/ --root-path /my-repo     # served under a sub-path (a GitHub Pages project)

This writes ``site/index.html``, ``site/<path>/index.html``, ``site/_rational/theme.css``,
a ``404.html`` and a copy of every directory mounted with ``app.static``; with client components,
also ``runtime.js``, ``islands.js`` and each component's compiled module. A route that ends in
``.html`` keeps that file name, so ``/docs/faq.html`` is written as ``site/docs/faq.html`` and an
existing site keeps its URLs. With ``--root-path``, root-relative links and ``app.static`` URLs get the
prefix, as they do when serving. Only pages that work without a server are exported: those with no
``auth="required"`` and no server events (event handlers on server components). Client components
are fine, since they run in the browser. Everything else is listed as skipped with the reason, and the command exits
non-zero if nothing could be exported. The same export is available from code as
:func:`rational.export.export_site`.

A route with path parameters is exported once per value listed in ``paths`` (a list, or a function
returning one — an ``async def`` works too, so a database query can bring the values), so one class
can produce a whole documentation site::

   @app.page("/docs/{slug}.html", paths=[{"slug": slug} for slug in DOCS])
   class Doc(Page):
       slug: str

Options for sites that already exist and must keep looking exactly the same:

* ``--relative`` (``relative=True``) links each page's assets and root-relative links relative to that
  page (``../_rational/...``, ``../about``), so the site also works under any prefix.
* ``--no-404`` (``not_found=False``) writes no ``404.html``. A page registered at ``/404.html``
  replaces Rational's own.
* ``App(theme=None)`` leaves out the theme stylesheet and its reset. ``Style`` values still
  compile, but their ``var(--rw-...)`` colors and spacing are undefined unless your CSS defines them.
* Pages without the browser runtime that are built with ``h()`` only get no ``<style>`` element unless they use
  ``Style``, and no ``data-rw-*`` attributes, so a strict ``style-src 'self'`` policy holds.
* To reproduce existing HTML exactly, build it with :func:`rational.h` rather than ``Text`` or
  ``Row``, which bring their own styles. ``h()`` writes no whitespace between children: where
  the layout depends on the space between inline elements (``<img> <span>``), add ``" "``.

Request logging and tracing
---------------------------

Every HTTP response includes an ``X-Request-ID`` header (except the plain 500 of an unhandled
exception and the answer to a CORS preflight). A valid ID supplied by the
caller is preserved; otherwise Rational generates one. The ``rational`` standard-library
logger emits structured ``LogRecord`` fields for request completion and event dispatch,
including the request ID and elapsed milliseconds. They have the level ``INFO``, which Python shows only once your app
configures logging. Slow page renders are logged at
``WARNING``; the default threshold is 100 ms.

.. code-block:: python

   app.logging.configure(
       request_id_header="X-Request-ID",
       slow_render_threshold_ms=75,
   )

To emit OpenTelemetry spans for requests, page renders and event dispatch, install
``rational[telemetry]``, configure an OpenTelemetry SDK provider/exporter in the host
application, then enable tracing:

.. code-block:: python

   app.logging.configure(opentelemetry=True)

The framework does not install or configure an exporter, so the host application retains
control over where telemetry is sent.

API-only apps and a static front end
------------------------------------

A Rational app can be just an API. ``api_only=True`` serves ``@remote`` services and nothing
else (no pages, no runtime script, no event or stream endpoints). Because there is no session
cookie, callers authenticate with a token, and CSRF does not apply::

    app = App(api_only=True, cors_origins=["https://my-site.example"])

    @app.authenticate
    def bearer(ctx):
        header = ctx.request.headers.get("authorization", "")
        return verify_token(header.removeprefix("Bearer ")) if header.startswith("Bearer ") else None

    @app.service
    class Notes(Service):
        @remote(auth="required")
        def mine(self) -> list[Note]: ...

``cors_origins`` allows those browser origins to call the API prefix (and only the API prefix).
Credentials are never allowed cross-origin, so the session cookie is not sent: use the bearer
token. Use ``["*"]`` for a public API. OpenAPI is at ``/api/openapi.json`` for generating clients.

Pair this with :ref:`static export <static-export>` for the pages: ``--export`` the site to any
static host and run the API anywhere that serves ASGI. The pages call the API with ``fetch``
(or ``rational.call`` on an interactive page).

How many workers, how much memory
---------------------------------

These rules come from a load test of the whole setup (:doc:`benchmarks`). Run it on your own server to know better.

* **One worker for each processor core that the app may use.** A worker uses one core. Leave one for the database, if it runs
  on the same computer. More workers than cores do not answer more.
* **A worker answers some 100 clicks a second** when a click draws a page of 160 elements again, reads and writes the session
  and saves a row in the database. People click every few seconds at most, so that is several hundred visitors who are
  busy at the same moment. What a click costs is mostly what it draws: put what changes in a component of its own, and
  the rest of the page is left alone.
* **Memory: 70 to 80 MB for a worker with nothing to do, plus its open pages.** Reckon with 60 to 90 KB for each open
  tab if the page is small, and with half a megabyte if it has 40 rows of texts and buttons that people click. A
  closed tab counts until ``Limits.page_ttl`` (30 minutes) is over.
* **Choose** ``Limits(max_pages=...)`` **so that they fit.** The default, 5,000 for each worker, is right for small pages
  and too many for large ones: 5,000 times half a megabyte is 2.5 GB. With page snapshots, a page view that has to go
  is no loss: the next click brings it back.
* **The memory does not shrink** when visitors leave. Python keeps it and uses it for the next ones, so look at whether it goes on
  growing from one busy hour to the next, not at whether it falls.
* **Several workers: sticky routing** (:doc:`howto/workers`), and restart them one after the other
  (:ref:`restart-without-a-gap`).

Other deployment strategies
---------------------------

Any ASGI server
   ``App`` is an ASGI application::

      uvicorn app:app --host 0.0.0.0 --port 8000 --proxy-headers
      gunicorn app:app -k uvicorn_worker.UvicornWorker -w 1    # pip install uvicorn-worker

The module entry point
   Run an app without a ``__main__`` block, or with an import string::

      python -m rational path/to/app.py --prod
      python -m rational mypackage.web:app --prod --workers 2

Inside an existing FastAPI application
   ::

      api = FastAPI()
      api.mount("/app", rational_app)          # or add routes to rational_app.fastapi

   A mounted app gets no start or stop events: call its ``on_startup`` hooks from the host application.

Behind a reverse proxy / CDN
   Terminate TLS at the proxy, forward ``X-Forwarded-Proto`` so cookies get ``Secure``,
   and cache ``/_rational/*.js|css`` aggressively (their URLs are content-hashed). Unless the
   proxy runs on the same machine, list its address in ``FORWARDED_ALLOW_IPS``: the app ignores
   ``X-Forwarded-*`` headers from anyone else, so every visitor would seem to come from the proxy
   (one rate limit for all of them) and cookies would lose ``Secure``.

   To talk to the proxy over a Unix socket, keep the socket in a folder only the app and the proxy can enter: uvicorn
   makes a new socket world-writable (mode 0666), so the folder's permissions are what keep other local users out. A
   socket has no address to put in a list, so tell uvicorn to trust whoever can enter the folder
   (``--forwarded-allow-ips=*``), and let the proxy replace ``X-Forwarded-For``, not add to it. With systemd::

      [Service]
      User=myapp
      Group=www-data
      RuntimeDirectory=myapp
      RuntimeDirectoryMode=0750
      ExecStart=/srv/myapp/.venv/bin/uvicorn app:app --uds /run/myapp/app.sock --proxy-headers --forwarded-allow-ips=*

   and point the proxy at it (nginx: ``proxy_pass http://unix:/run/myapp/app.sock;``).

Containers
   .. code-block:: dockerfile

      FROM python:3.13-slim
      WORKDIR /srv
      COPY requirements.txt .
      RUN pip install --no-cache-dir -r requirements.txt
      COPY . .
      ENV RATIONAL_ENV=production
      CMD ["python", "app.py", "--prod"]

   ``requirements.txt`` is the one ``rational new`` writes (add ``rational[db]`` and your database
   driver if you use one). Copying it first lets Docker reuse the installed packages when only your
   code changes.

Content Security Policy
   ``App(csp=True)`` sends a strict policy with a per-response nonce. No inline
   scripts are generated, and no inline ``style=`` attributes except on the built-in error and offline pages, whose own
   policy allows them.

HTTPS only
   ``App(hsts=31_536_000)`` tells browsers to use only HTTPS for the site for a year. Read "HTTPS only (HSTS)" in
   :doc:`security` first: it cannot be taken back before it expires.
