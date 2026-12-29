Troubleshooting and FAQ
=======================

Most errors a visitor can meet come from the framework's own routes: the ones that receive events,
open push streams and serve pages. This page lists the ones you will see in the browser's Network
panel or in your logs, what each means, why it happens and what to do.

How to read them
----------------

The routes under ``/_rational/`` and the ``@remote`` endpoints answer errors in one JSON shape, and
the page's own errors are a small HTML page with the status and a message::

   {"error": {"code": "expired", "message": "This page expired"}}

Open the browser's developer tools, find the request to ``/_rational/event`` and read its response:
``error.code`` is the stable part, ``error.message`` is for people. The browser runtime handles the four
statuses below for you. For 409, 429 and a handler that failed it also fires an ``rw:error`` event on the element (or on
``document``), with the error as ``event.detail``, so your own script can react; a 410 and a
403 ``session`` reload the page at once, and a 403 ``csrf`` is first tried again.

.. list-table::
   :header-rows: 1
   :widths: 12 28 60

   * - Status
     - Codes
     - In short
   * - 410
     - ``expired``, ``version``
     - The server no longer has this page view (or speaks another protocol version): the browser reloads.
   * - 409
     - ``stale_revision``
     - The browser's copy of the page is behind the server's, or the visitor signed out: the browser reloads.
   * - 403
     - ``session``, ``csrf``, ``origin``
     - The request does not belong to this browser's session: the browser retries once or reloads.
   * - 429
     - ``rate_limited``, ``too_many_streams``
     - A rate limit was hit: the event did not run, and a notice says so.

HTTP 410: "This page expired"
-----------------------------

**What you see.** After a click or a keystroke the page reloads on its own. Whatever the visitor had
typed and not yet sent is lost, and the click that triggered it did not run. In the Network panel, the
``POST /_rational/event`` request has status 410 and the body ``{"error": {"code": "expired", ...}}``.

**Why.** An event names a :term:`page view`, and the server no longer holds it. A page view lives in the
memory of one worker, so it is gone when:

* the app restarted (a deploy, a crash, or, in ``--dev``, every time you save a file);
* it was idle for longer than ``Limits.page_ttl`` (30 minutes) and was swept;
* its session holds more than ``Limits.pages_per_session`` page views (16): the oldest goes first, so
  the tab opened first stops working when a visitor opens a seventeenth;
* a pool is full (``Limits.max_pages``, or ``max_new_pages`` for first-time visitors) and this was
  the view used least recently in it;
* its address holds more than ``Limits.pages_per_ip`` page views (500);
* another worker answered, and this one never held the view (several workers without sticky
  sessions or page snapshots).

``version`` (message "The page is out of date") is the same answer for a different reason: the page was
rendered by a server that spoke another protocol version than this one. It follows an upgrade of the
framework, while old pages were still open. A reload fixes it.

**What to do.**

* One visitor now and then: nothing. The reload is the recovery.
* Many visitors after every deploy: give the app page snapshots, so that any worker can rebuild a page
  view it does not hold (``App(page_snapshots=...)``, see :doc:`running`). Persist sessions too: a page
  is rebuilt only for the session that owns it, so with sessions in memory a restart still ends in a reload.
* Several workers: use the checklist in :doc:`howto/workers`.
* Tabs left open for hours: raise ``Limits(page_ttl=...)``, or accept the reload.

A page that sets ``status = 410`` ("gone") is a different thing: that is the HTTP status of the page
itself, chosen by your code, and has nothing to do with this error.

HTTP 409: "This page changed in another request"
------------------------------------------------

**What you see.** The page reloads on its own, as with 410. The response has the status 409, the code
``stale_revision`` and an action that tells the browser to reload. There are three messages:

* "This page changed in another request; reload it before continuing";
* "This page changed on another server; reload it before continuing" (page snapshots only);
* "Please sign in to continue".

**Why.** Every event carries the revision of the page view that the browser has seen, and the server
raises the revision by one with each event. A mismatch means the browser's copy is behind. The runtime
sends one event at a time per page, so a single tab does not cause it. It happens when something else
also acts on the same page view: a script or a test that replays an event, or, with page snapshots,
two workers handling events for the same page at the same moment (one wins, the other gets the second
message). The third message is a different case: the page needs ``auth="required"`` and the visitor has
signed out, in another tab or because the session expired, so the reload leads to the sign-in page.

A fourth message, "This part of the page changed; it has been refreshed" (code ``stale``), is not a 409: it comes with
status 200 (an upload to a file input that changed does get 409 ``stale``). The button or row that was clicked is not
on the page any more, as after a double click on "Delete", so nothing ran, and the server sent the whole page again.
If it comes when a visitor clicks quickly on the same button of a list, give the rows ``key=``
(:ref:`handler-identity`).

**What to do.** Nothing for the visitor. If you see it often, look for a second client driving the same
page view, and for several workers writing the same snapshot: sticky routing avoids that (see
:doc:`running`).

HTTP 403: "Session mismatch" and "Invalid CSRF token"
-----------------------------------------------------

Several different 403 answers come from the framework's routes. Read ``error.code``:

``session`` (message "Session mismatch", or "Please sign in to continue" on a stream)
   **What you see.** After an event, the page reloads. On a push stream, live updates stop until the
   next reload. **Why.** The event or stream names a page view, but the cookie in the request does not
   name the session that page view belongs to: the browser sent no ``rw_sid`` cookie (the visitor
   cleared cookies, or the browser blocks them for the site), or the cookie of another session. On a
   stream for an ``auth="required"`` page, the visitor has signed out. **What to do.** Nothing for the
   visitor: the reload gives them a new session. If it happens to many people, check that the site can
   set its cookie (a proxy that drops ``Set-Cookie``, or ``App(secure_cookies=True)`` on plain HTTP).

``csrf`` (message "Invalid CSRF token", or "Missing CSRF header" on an API call)
   **What you see.** Usually nothing: the runtime fetches the current token from ``/_rational/csrf``
   and sends the event once more, and reloads if that fails too. A sign-in or sign-out in another tab
   changes the token, which is the usual cause. **Why.** Events and every ``@remote`` call other than
   ``GET`` must carry the session's token in the ``X-RW-CSRF`` header, so that another site cannot act
   with the visitor's cookie. **What to do.** In your own code, call services with ``rational.call``,
   which adds the header. From another client that sends cookies, send the header (any value works for
   a request with no framework session; with one it must match the session's token, which
   ``GET /_rational/csrf`` returns). A client that authenticates with a bearer token, and sends no
   cookies, needs no header.

``origin`` (a WebSocket handshake, or an upload)
   **What you see.** With ``App(websocket=True)`` the page falls back to server-sent events, and
   everything still works. **Why.** A WebSocket handshake must carry an ``Origin`` header with the same
   host (and port) as the ``Host`` header. A reverse proxy that rewrites ``Host`` breaks that
   comparison. **What to do.** Forward the original ``Host`` header (:doc:`howto/proxy`).

``forbidden`` (message "Not allowed")
   The visitor lacks a role or a permission that ``auth=`` or ``@requires`` asks for (:doc:`roles`), or your code raised
   :class:`~rational.errors.Forbidden`.

HTTP 429: "Too many requests"
-----------------------------

A rate limit answered. These are the limits (uploads have two of their own, see :doc:`uploads`):

"Too many events" (code ``rate_limited``, on ``POST /_rational/event``)
   **What you see.** The click or keystroke does nothing but show a notice (a stream of small events, such
   as pointer moves, shows none). No patches come back, and optimistic changes
   are put back. In ``--dev`` the browser console logs a warning. **Why.** One browser session may send
   ``Limits.event_burst`` (40) events at once and then ``Limits.event_rate`` (20) per second, however
   many page views it has open. Normal use does not come close; a script, a handler wired to a very
   fast event, or a bug that makes the page send events in a loop does. **What to do.** Find what sends
   so many events. Raise the limits only if the traffic is real.

"Too many requests; try again in N s" on a page
   **What you see.** An HTML page with status 429 and a ``Retry-After`` header. **Why.** Either the page class has ``@limit(...)`` and this client used its budget, or this is the
   new-visitor limit: one IP address may open at most ``Limits.new_visitor_pages`` (``"60/minute"``)
   interactive page views without a session cookie, and no cookie is set on the refusal. Behind a reverse
   proxy that the app does not trust, every visitor has the proxy's address, so they share one budget.
   **What to do.** Run with ``--prod`` and list the proxy in ``FORWARDED_ALLOW_IPS`` (:doc:`howto/proxy`).
   If a load test or a crawler that keeps no cookies trips it, raise ``new_visitor_pages`` or set it to
   ``None`` and limit at the proxy.

"Too many requests; try again in N s" on an event or ``@remote`` call
   **Why.** The handler or method has ``@limit(...)`` and this client (by IP, user or session, as you
   chose with ``per=``) used its budget. The JSON error has ``details.retry_after`` in seconds;
   ``@remote`` answers also carry a ``Retry-After`` header. **What to do.** An event's message is shown to
   the visitor; show a ``@remote`` call's yourself. Raise the rate if it is too tight. The counts live in memory unless you gave the limiter a shared store
   (see :doc:`howto/workers`).

"Too many open streams for this page"
   **What you see.** Code ``too_many_streams`` on ``GET /_rational/stream`` (a WebSocket handshake gets HTTP 403):
   live updates start when a later try succeeds. **Why.** A page view holds at most four open push streams, and a
   fifth tried to connect. The browser opens its own again after a drop, and each connection that was not closed
   counts until the server notices. **What to do.** Usually nothing: it follows many reconnects at once. If a proxy
   keeps dead connections alive, give it shorter timeouts (:doc:`howto/proxy`).

A :class:`~rational.Socket` answers a message sent too fast in the connection itself
(``{"error": {"code": "rate_limited", ...}}``); that is not an HTTP status.

``ClientCompileError``
----------------------

**What you see.** The page that contains a :class:`~rational.ClientComponent` answers with status 500.
In ``--dev``, the error page names ``ClientCompileError``, shows the file, the line and the
reason. In production, the visitor gets a plain "Internal Server
Error", and the exception goes to the log and to your ``app.on_error`` hooks (kind ``"page"``).

**Why.** A client component is compiled from Python to JavaScript the first time the server renders
it, and the compiler supports a subset of Python (see :doc:`client-components`). Anything outside it
raises :class:`~rational.client.ClientCompileError` (a ``TypeError``), with a message such as:

* ``self.context is only available on the server, not in client code``: client code cannot reach the
  context, the session or the database. The same goes for other ``self.`` attributes that belong to
  server components;
* ``name 'x' is not defined``, ``f() cannot be called in client code`` or ``X values are not
  available in client code``: a function or a value that the compiler cannot translate or inline;
* ``client component state must start as JSON data``: ``State`` needs numbers, strings, booleans,
  ``None``, lists and dicts. ``State(query=...)`` is refused too; keep it in a server component around;
* ``q is a prop; props are read-only``: copy the prop into a ``State`` to change it;
* ``... is not a @remote method of a registered service``: ``self.remote(...)`` takes the method of a
  service that was added with ``@app.service``;
* ``cannot read the source of ...``: the compiler reads your ``.py`` file, so a component defined
  in a REPL or with ``exec`` cannot be compiled.

**What to do.** Read the line the message names. Either rewrite it with what the compiler supports, move
the work to a ``@remote`` service and call it with ``await self.remote(Service.method, ...)``, or make
that component a normal server component. To catch the error before a visitor does, compile it in a
test: ``app.client_module(MyComponent)`` raises the same error without rendering a page.

Other questions
---------------

**Everyone is signed out after each deploy.** Sessions live in the process's memory by default. Give
the app a persistent session store (:doc:`running`).

**Every visitor shares one rate limit, and cookies lack** ``Secure`` **behind my proxy.** The app trusts
``X-Forwarded-*`` headers only from ``FORWARDED_ALLOW_IPS`` (``127.0.0.1`` by default). List the
proxy's address, and make the proxy send ``X-Forwarded-Proto`` (:doc:`howto/proxy`).

**A file served from** ``app.static`` **works on my laptop and is a 404 on the server.** Windows and
macOS ignore capitals in file names and Linux does not. In ``--dev``, the app logs a warning the first
time a URL is spelled differently from its file.

**Live updates stop behind my proxy, or arrive in bursts.** The proxy is buffering the stream or
closing it when it is idle (:doc:`howto/proxy`).

**A client component stays empty after a deploy.** The console says ``[rational] Client components that do not work``, with their
names and the scripts that did not run. The page is from before the deploy, and a reload brought the same page: a CDN still
has it, or the host's cache time for pages is long. Drop the CDN's copies when you deploy, and keep the old scripts
for a while (:ref:`component-scripts`).

**An exception in a handler shows "Something went wrong".** In production the visitor sees that, in a notice at
the bottom of the window, and the log gets the traceback; ``--dev`` shows the real message. Send tracebacks to your
error tracker with ``app.on_error`` (see :doc:`batteries/observability`). When you know what may fail, such as a
payment provider that is down, catch it in the handler and say something more useful.

The same notice tells the visitor about a rate limit and a lost connection. To show these in your own way,
listen for the events that announce them, and call ``preventDefault()`` to leave the notice out::

    for (const type of ["rw:error", "rw:offline"]) {
      document.addEventListener(type, (event) => {
        event.preventDefault();
        myBanner.textContent = event.detail.message;  // in the visitor's language, if you translated it
      });
    }

To change only its look, style ``[data-rw-notice]`` in your own stylesheet, with ``!important``.
