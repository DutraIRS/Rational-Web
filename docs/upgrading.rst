Upgrading
=========

Rational Web is in alpha. Before 1.0, a minor version (0.5 to 0.6) may break the API, and a release can change
a default. The rules below keep an upgrade small.

How to upgrade
--------------

1. **Pin the version** of the package in ``requirements.txt`` or your lock file, with its extras:
   ``rational[db,redis]==0.5.1a1``. pip skips pre-release versions such as ``0.5.1a1`` when a stable one
   exists; ask for them with ``--pre``, or name the version.
2. **Read the changelog** between your version and the new one. ``CHANGELOG.md`` in the repository lists every
   release; this page picks out what needs you to do something.
3. **Upgrade in a branch**, change what the sections below say, and **run your tests** (see :doc:`testing`).
   Run ``--dev`` and click through the pages that matter: the framework's errors name the line to change.
4. **Upgrade all workers together.** Several releases changed what stores and the bus hold (below), so two
   versions side by side do not share records.

The versions below are in the order you meet them. If you skip a release, do the steps of every release you
skipped.

Version 0.6.2a1
---------------

From 0.6.1a1. The admin panel has a new look; nothing to change in your code. A test that looks for
"Delete the selected rows" on a list page must select a row first: the button shows only then.

The panel also has a new Diagrams page at ``/admin/diagrams`` (see :doc:`batteries/diagrams`). If you
register a model whose table is named ``diagrams``, ``register`` now raises ``ValueError``: pass
``Admin(..., diagrams=False)`` to keep that model's pages.

Version 0.6.1a1
---------------

From 0.6.0a1. Two fixes, and nothing to change in your code. In an admin panel with several models, every
model can be saved again (only the first one saved could be), and the panel's pages are centred and padded,
where they touched the window's left edge.

Version 0.6.0a1
---------------

From 0.5.1a1. The release of the code review of 5 December 2026 and the 0.6 batteries.

Things that now fail or refuse where they used to pass:

* **Constraints on ``Annotated`` types are enforced.** ``limit: Annotated[int, Field(ge=1, le=100)]`` on a
  ``@remote`` parameter, a page path parameter, an event handler's payload or ``Socket.receive``'s message was
  read without its constraint. Now ``?limit=100000`` is a 422. Check that your constraints say what you meant.
* **A type that cannot be resolved is an error.** A path parameter, an event handler's payload, a
  ``Socket.receive`` message or a ``@remote`` method's parameters and return type whose annotation cannot be
  resolved (a name imported only under ``if TYPE_CHECKING:``) fails when the page is registered or rendered,
  with a message that names it. Import the type at run time.
* **``auth=`` takes ``"required"``, ``role(...)`` or ``permission(...)``.** Another text, such as
  ``auth="admin"``, raises a ``ValueError`` where it is declared. It used to protect nothing. Write
  ``auth=role("admin")`` (:doc:`roles`).
* **A visitor without the role gets 403**, and roles are checked on every request, including open streams.
* **Radio groups, comboboxes, date pickers and data grids check on the server** that the value was one they
  offered (or a date in range, or a sortable column). A value built by hand in a test must be a valid one.

Limits that now count more:

* **One IP address holds at most 500 page views** (``Limits.pages_per_ip``). An office or school behind one
  address shares that: raise it for an intranet, or set it to ``None``. A warning in the log says when an
  address reaches it; that address may be a reverse proxy the server was not told about
  (``FORWARDED_ALLOW_IPS``, :doc:`cli`).
* **An IPv6 ``/64`` network counts as one address** for the page-view quota, ``new_visitor_pages`` and
  ``@limit(per="ip")``.
* **``@limit`` on a ``@remote`` method also counts calls a client component makes while the server renders it**
  (``await self.remote(...)`` in ``mount()``).

Changes for code that plugs into the framework:

* **A session backend needs ``discard(session)`` and an ``on_saved`` attribute** (``None``, or a coroutine
  function the store calls after each write), **a bus needs ``async close()``**, and a session backend or job
  store needs ``close()``. The built-in ones have them.
* **``SessionDriver`` is now ``KeyValueStore``** and has a sixth method, ``close()``. The old name still works.
* **``Accounts(store=...)`` takes a key-value store** (``RedisSessionDriver(url=...)``), not a job store; passing
  ``jobs.store`` is an error that says so. Leave ``store`` out to use the app's persistent session store, which
  makes a sign-in link work once across all workers. ``Accounts`` is abstract: a subclass without ``find()`` and
  ``get()`` fails when it is created.
* **``App.websocket_context()`` is gone.** Use ``app.context_for(conn)``, which takes a WebSocket as well as a
  request.
* **The protocol constants** (``PROTOCOL_VERSION``, the ``/_rational/...`` paths, the WebSocket close codes) are
  in ``rational.wire``. A page's push stream is ``runtime.push``: ``subscribe()``, ``unsubscribe()``,
  ``publish()`` and ``schedule()`` replace ``PageRuntime.schedule_push()``.
* **``PageRuntime.requires_user`` is now ``PageRuntime.auth``**, the value the page declared.
* **A provider that names the person in its token answer** overrides ``Provider.identify(...)``. The sign-in
  flow no longer checks for ``Apple`` by type, and ``Apple.user()`` raises ``NotImplementedError``.
* **``RedisBus()`` without a client or URL raises ``ValueError``** (it raised ``TypeError``).
* The ``@remote``, ``@limit``, ``@human``, ``@timeout`` and ``@threaded`` marks on functions have private names
  now, listed in ``rational.markers``. Code that read ``__rw_remote__`` and the like must use those.

Behaviour you may notice:

* Pages with any ``auth=`` are left out of static exports and sitemaps, not only ``auth="required"`` ones.
* ``ModelForm`` shows a required ``Literal`` or ``Enum`` of up to four strings as radio buttons and a ``date``
  field as a date picker. ``json_schema_extra={"widget": "select"}`` keeps the select.
  ``ModelForm(submit_label=)`` defaults to ``None``, the translatable "Submit".
* An exact ``.zero``, ``.one`` or ``.two`` catalog entry wins only for a count shown without decimals.
* Every app now answers ``/_rational/live`` and ``/_rational/ready``. Do not use those paths for your own
  routes (:doc:`health-and-metrics`).
* Page snapshots (``page_snapshots=``) are deleted when the visitor signs in or out, and a page nobody has used
  keeps its snapshot for an hour, not a day.
* Requests refused by ``new_visitor_pages`` no longer create a session.
* ``@remote`` answers are ``Cache-Control: no-store`` (they had no header). A ``GET`` that a CDN may cache
  declares it: ``@remote(method="GET", cache_control="public, max-age=60")``.
* A page without its own ``cache_control`` is ``private, no-cache`` for a visitor who sends a cookie or an
  ``Authorization`` header, and a page with ``auth=`` is ``private`` whatever it declares.

Version 0.5.1a1
---------------

From 0.5.0a1. The release of the code review of 24 November 2026.

* **Limits moved into ``Limits``.** ``page_ttl``, ``max_pages``, ``event_burst``, ``event_rate``,
  ``max_event_bytes``, ``max_request_bytes`` and ``handler_timeout`` are no longer ``App`` arguments: passing
  one raises a ``TypeError``. Write ``App(limits=Limits(page_ttl=600, max_pages=2000))``. New in ``Limits``:
  ``max_new_pages``, ``pages_per_session`` and ``new_visitor_pages``.
* **Everyone signs in again, once.** Persistent session stores key their records by a SHA-256 of the session id,
  so existing records are not found, and open pages reload. Do it at a quiet time.
* **Events are limited per browser session**, not per page view, and a visitor with no cookie may open at most
  60 interactive page views a minute from one address (429 past that).
* **``@remote`` calls other than ``GET`` need the ``X-RW-CSRF`` header** when the request carries cookies but has
  no framework session, which is an app that signs people in with its own cookie. ``rational.call`` and the
  Swagger page send it. Request bodies must be JSON (415 otherwise). Clients of such an API from other code add
  the header, or authenticate with a token instead of a cookie.
* **Stripe.** ``stripe.checkout_url(self.context, ...)`` takes the page's context as its first argument, and a
  link that names a ``customer`` must be bound to it. Links expire after an hour (``link_ttl``; it was 24
  hours). A site path needs ``Stripe(base_url=...)`` outside ``--dev``: the request's ``Host`` header no longer
  decides where Stripe sends the customer back.
* **``SMTP(security="none")`` refuses a ``username``** unless the server is on this machine.
* **OpenID Connect discovery must name the issuer you configured**, or sign-in stops.
* Session changes on the bus carry a hash of the session id, not the id. Use the same version on every worker.

Version 0.5.0a1
---------------

From 0.4.0a2.

* **``rational db revision --autogenerate`` refuses an app whose metadata has no tables.** Pass
  ``Database(url, metadata=Base.metadata)``. Compared with no tables, it used to write an empty revision, or one
  that dropped every table (:doc:`cli`).
* **Under ``--root-path``, or mounted in another ASGI app, the app's root-relative URLs get the prefix**:
  links, images, forms, ``app.static`` files and the favicon. Write them as if the app were at ``/``. URLs that
  already start with the prefix are left alone, so code that added it by hand keeps working
  (:doc:`running`).
* ``--dev`` runs ``on_shutdown`` hooks on restart (also on Windows), and gives the app 10 seconds to stop
  before it is killed. A hook that takes longer is cut off.

Version 0.4.0a2
---------------

From 0.4.0a1.

* **Removed:** ``app.frame_origins``, ``app.extra_script_origins``, ``app.style_origins``,
  ``app.script_origins``, ``app.housekeeping``, ``http.security_headers``, ``StyleSheet.css`` and
  ``PageResumer.forget``. For the origins your pages need, add them to ``app.csp_sources`` by directive
  (:doc:`security`).
* **``Stripe`` and ``StripeError`` are not in ``rational``.** Import them from their module:
  ``from rational.stripe import Stripe``.
* **Request bodies are limited** to 10 MiB, and answer 413 past it. This is ``Limits.max_request_bytes`` today.
* **``scrypt`` uses lighter settings** (16 MiB per password, an OWASP-listed setting). Passwords hashed with the
  old ones still verify; ``password_needs_rehash`` tells you which to hash again.
* **``jobs.every()`` runs at the start of each interval only**, not at startup or on every restart. A job that
  must run at startup is started by an ``on_startup`` hook.
* **``Repository.page`` orders by primary key** unless told otherwise.
* **The refusal for a changed session has the code ``session``**, not ``forbidden``, so a handler that raises
  ``Forbidden`` shows its own error. Code that tested for ``forbidden`` tests for ``session``.
* **A ``Socket`` queues messages** (``queue_size``, 256) and ``send`` no longer waits for the client; a client
  that stops reading is disconnected with code 1013. ``Socket.auth = "required"`` is checked with every
  message.
* **Cookie names that start with ``rw_`` are reserved**, ``rw_oauth`` included.
* ``Captcha`` no longer adds its script to ``app.scripts``; the script loads only on pages with a
  ``HumanCheck``.

Before 0.4
----------

Releases before 0.4.0a1 are in ``CHANGELOG.md``. For anything from 0.3 or earlier, read it from your version
up.
