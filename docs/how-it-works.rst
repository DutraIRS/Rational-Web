How it works
============

Rational Web runs your Python on the server. The browser shows what the server renders, tells the
server what the visitor did, and applies the changes the server sends back. This page walks through
one visit, then defines every term the rest of the documentation uses.

.. figure:: _static/how-it-works.svg
   :alt: A diagram in three parts. At the top left, the browser holds the page, runtime.js and the
      client components. At the top right, one server worker holds the page view, the session, the
      services and the background tasks. Four arrows join them: 1, a GET request for the page with
      HTML back; 2, a POST request for each event with patches back; 3, a push stream of patches
      over server-sent events or a WebSocket; 4, a fetch call to the JSON API. At the bottom, a box
      shared by every worker holds the session store, the page snapshots, the bus and the database;
      it matters only when the app runs on several workers.
   :align: center
   :width: 100%

   The numbers match the steps below.

A visit, step by step
---------------------

1. **The browser asks for a page.** The server finds the :term:`page` class for the URL, creates an instance, calls
   ``mount()`` and ``render()`` and turns the tree of components into HTML. A page with no event handlers, browser
   operations or client components is just that HTML: no script, nothing kept on the server. A page with handlers (or
   background tasks, or ``Suspense``) also gets a :term:`page view`, held in the server's memory under a random id.
   The HTML carries that id, the session's CSRF token and the few URLs the runtime needs, and loads :term:`runtime.js
   <runtime>`.

2. **The visitor does something.** A click, a typed value or a submitted form becomes an
   :term:`event`: one ``POST`` to ``/_rational/event`` with the page id, the page's revision, an
   opaque handler id and the payload. The server checks that the page exists and belongs to the
   session in the cookie, that the CSRF token matches, that the session is within its rate limit and
   that the revision is current. It validates the payload against the handler's annotations, runs
   the :term:`handler`, re-renders only the components that read the :term:`state` that changed, and
   answers with :term:`patches <patch>`. The runtime applies them to the page in place.

3. **The server pushes changes.** Some changes do not start with a click: a background task, a ``Suspense`` block that
   finished loading, another tab of the same browser that changed session data (with ``App(live_session=True)``). The
   server sends those patches down the :term:`push stream`, which the runtime opened when the page needed one:
   server-sent events by default, a WebSocket with ``App(websocket=True)``.

4. **Code calls a service.** Server components call a :term:`service` in the same process
   (``self.use(Service)``). Everything else, including :term:`client components <client component>`,
   other front ends and ``curl``, calls its :term:`remote methods <remote method>` over HTTP, under
   ``/api``. Nothing is reachable from the browser unless it is marked ``@remote``.

5. **With several workers, state moves into shared stores.** One :term:`worker` is one server
   process, and a page view lives in the memory of the worker that rendered it. When the app runs on
   several, the pieces that must be shared go to a :term:`store` that every worker reads: the
   sessions, the :term:`page snapshots <page snapshot>` that let any worker rebuild a page view, and
   a :term:`bus` that carries messages between workers. :doc:`howto/workers` is the checklist.

What lives where
----------------

.. list-table::
   :header-rows: 1
   :widths: 24 38 38

   * - What
     - Where it lives
     - What happens when it is lost
   * - A page view (components and their ``State``)
     - Server memory, in the worker that rendered it; idle views are dropped after
       ``Limits.page_ttl`` (30 minutes)
     - The next event gets HTTP 410 and the browser reloads the page (:doc:`troubleshooting`)
   * - The session (who is signed in, session data, the CSRF token)
     - Server memory by default; a persistent store with ``App(session_store=...)``. The browser
       holds only the opaque ``rw_sid`` cookie
     - Everyone is signed out when the process restarts, unless the store is persistent
   * - Page snapshots
     - Only with ``App(page_snapshots=...)``: a store
     - Without snapshots, a lost page view cannot be rebuilt
   * - Client component state
     - The browser, in the page; the server sent the first render
     - A reload starts it again
   * - Your data
     - Your database, behind a service
     - Not the framework's business

What this means for you
-----------------------

* **Handlers and renders run on the server.** Their code, secrets and data never reach the browser (only the code of a
  client component does).
  Only what you render is sent.
* **State belongs to a page view.** ``State`` on a component lasts as long as that visit; for
  anything that must outlive it, use the session or a database.
* **The server is the source of truth.** A browser-side change survives only until the server
  changes the same thing (see :doc:`components`, browser-local operations).
* **One process is the easy case.** Everything above works with no setup on one worker. Several
  workers, or restarts that must not log people out, need the stores in step 5.

Glossary
--------

.. glossary::
   :sorted:

   page
      A :class:`~rational.Page`: a component registered at a URL with ``@app.page("/path")``.

   component
      A Python class that turns its props and state into a piece of the page in ``render()``. Server
      components run on the server; a :term:`client component` runs in the browser.

   state
      A :class:`~rational.State` attribute of a component. Reading it while rendering records a
      dependency, and assigning a different value re-renders the components that read it.

   handler
      A method or function passed as ``on_click``, ``on_submit`` and the like. It runs on the server
      when the browser reports an :term:`event`; the browser only knows an opaque id for it.

   page view
      One visit to an interactive page: the page instance and its tree of components, with their state, held in the
      memory of one :term:`worker` under a random id. Opening the page again, in the same tab or another, makes a new
      page view. A page view is dropped after ``Limits.page_ttl`` idle seconds, when its session holds more than
      ``pages_per_session`` views or its address more than ``pages_per_ip``, or when the pools are full (see
      :class:`~rational.Limits`). Pages with no event handlers have no page view: their HTML is rendered and
      forgotten.

   event
      What the browser reports about something the visitor did: a click, an input, a submit. It is one
      ``POST /_rational/event`` request carrying the page id, the revision, a handler id and a payload
      that the server validates. The server answers with :term:`patches <patch>`.

   revision
      A counter of a :term:`page view`, raised by one with each event. The browser sends the
      revision it has seen, and an event that carries an old one is refused with HTTP 409.

   patch
      A change to the page, sent by the server: either a new HTML for one component (``morph``) or a
      list of small edits inside it (``edit``). The :term:`runtime` applies patches to the live page,
      so nothing reloads.

   runtime
      ``runtime.js``, the small script (about 23 KiB gzipped) that pages with events load. It sends
      events, applies patches, opens the :term:`push stream` and handles client-side navigation.
      Static pages do not load it.

   push stream
      The connection over which the server sends :term:`patches <patch>` the browser did not ask for:
      server-sent events at ``/_rational/stream``, or a WebSocket at ``/_rational/ws`` with
      ``App(websocket=True)``. A page opens one only when it needs one (background tasks,
      ``Suspense``, or session data that other tabs can change, with
      ``App(live_session=True)``). A page view holds at most four.

   session
      What the server remembers about one browser, found through the ``rw_sid`` cookie: who is signed in
      (``session.user``), the values you store in it and the :term:`CSRF token`. See
      :class:`~rational.session.Session`.

   CSRF token
      A random value the browser sends as ``X-RW-CSRF`` with every event and API call, so that
      another site cannot act with the visitor's cookie. ``rational.call`` and the runtime add it for
      you.

   page snapshot
      The part of a :term:`page view`'s state that survives a JSON round trip, saved in a
      :term:`store` after each event when you pass ``App(page_snapshots=...)``. A worker that gets an
      event for a page view it does not hold rebuilds the view from its snapshot instead of answering
      410.

   service
      A :class:`~rational.backend.Service` subclass: the operations on your data, bound to the current
      request (``self.user``, ``self.session``, ``self.db``). Components call a service in process
      with ``self.use(...)``.

   remote method
      A service method marked ``@remote``. It becomes an HTTP endpoint under ``/api`` with a typed
      request and response, a Swagger entry, a CSRF check and, with ``auth="required"``, a sign-in
      check.

   client component
      A :class:`~rational.ClientComponent`: its Python is compiled to JavaScript and runs in the
      browser, after the server has rendered it once. See :doc:`client-components`.

   island
      The place in the page where a :term:`client component` lives: an ``<rw-island>`` element holding
      its first render, its props and its state. The browser takes the island over and from then on
      renders it itself.

   worker
      One operating-system process running the app, for example one of ``--workers N``, or one
      container. Workers do not share memory, so what they must share goes to a :term:`store` or the
      :term:`bus`.

   sticky sessions
      A load balancer setting that sends every request of one browser to the same :term:`worker`. It
      lets several workers keep :term:`page views <page view>` in memory without snapshots.

   store
      A :class:`~rational.stores.KeyValueStore`: a small async key-value store with expiry that
      workers share. The app uses one for sessions (``PersistentSessionStore``), page snapshots, the
      rate limiter's counters and the once-only marks of sign-in links.

   driver
      A concrete :term:`store` class: ``MemorySessionDriver`` (one process), ``RedisSessionDriver`` or
      ``SQLSessionDriver``. The name is historical: ``SessionDriver`` is the old name of
      ``KeyValueStore``.

   bus
      A channel for short text messages between :term:`workers <worker>`: ``publish(channel, text)``
      and ``subscribe(channel, callback)``. ``MemoryBus`` works inside one process, ``RedisBus`` or
      ``PostgresBus`` across several. The app uses it for live sessions and WebSocket rooms.

Next
----

:doc:`components` explains props, state, identity and events in full. When something in this page
shows up as an error, :doc:`troubleshooting` says what it means.
