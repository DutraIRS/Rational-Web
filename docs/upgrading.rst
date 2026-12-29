Upgrading
=========

Rational Web is in beta, and its API has been frozen since 0.7.0b2: :doc:`stability` says what that covers. Before that, a
minor version (0.5 to 0.6) could break the API or change a default. The rules below keep an upgrade small.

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

The versions below are newest first. If you skip a release, do the steps of every release you skipped, from the
oldest up.

Version 0.8.2b1
---------------

From 0.8.1b1. An app needs no change.

A static site gets the fix for pages from before a deploy when you export and deploy it with this version. A browser that still
has the old ``runtime.js`` uses that one until it gets a new page.

If you copied ``aws/release-front.sh`` from the :doc:`deployment guide <deploy/static-and-api>`, take the new one: it no longer
deletes the component scripts of earlier releases.

Version 0.8.1b1
---------------

From 0.8.0b1. An app needs no change. Two things can look different, where a value had no effect until now:

* **A subclass that only sets an inherited prop** (``heading = "Posts"``, without repeating ``heading: str | None``) now gets that
  value. It kept the default of its base class. A value from a mixin counts too, in the order in which Python looks for it.
* **A client component that another one creates in the browser** now has the defaults of the props that are left out. They were
  ``None`` there.

``Page`` has three new attributes: ``og_type``, ``published_time`` and ``modified_time``. A page of yours that has a prop with one of
these names needs another name for it.

Version 0.8.0b1
---------------

From 0.7.0b2 (0.7.0b3 was not published). An app needs no change. **Upgrade if you run FastAPI 0.170 or later**: with 0.7.0b2 and older, a ``HEAD``
request ran the handler of an ``@app.endpoint`` that lists only ``GET``, so a mail scanner that looked at a link could confirm
or cancel something. If you cannot upgrade now, install ``fastapi<0.170``.

One thing can look different: **a shorthand in** ``style=`` **now replaces its parts**. ``Button("Save", style=Style(padding=4))``
kept the button's own ``padding_x`` and ``padding_y``, so ``padding`` did nothing; now it is the padding of the button. The same is
true of ``margin``, ``gap``, ``border``, ``overflow``, ``inset`` and ``layout``. Remove the ones that you did not mean.

Two things can stop a browser test:

* **The focus moves into a** ``Menu`` a quarter of a second after it opens, so wait for it (``expect(item).to_be_focused()``
  does).
* **In WebKit, the title of the page is also its first text**, in an invisible line that gets the focus after a page load, so that
  VoiceOver reads it. A test that finds the heading by the same text finds two: look for the heading by its role.

Version 0.7.0b2
---------------

From 0.7.0b1. An app needs no change. Two things can stop a test:

* **A toast has no role** ``status`` **any more**, because VoiceOver did not read it. Look for its text. A ``danger`` toast is still
  an ``alert``.
* **The admin panel's region for messages** (``role="status"``) is always on the page, and empty until there is something to say.

If you make the Redis client yourself and have many visitors, give it a ``BlockingConnectionPool``: redis-py's usual pool fails
when all its connections are in use. A store made with ``url=`` does this for you.

Version 0.7.0b1
---------------

From 0.7.0a1. **Upgrade if a client component calls a** ``@remote`` **method in** ``mount()`` **and keeps the result in a**
``State``: until now the page's HTML held the whole returned object, whatever the method's return type said. If a method
like that returned an object with something secret, such as a password hash or a token, treat it as seen by whoever
opened the page.

What can stop an app that worked:

* **Every** ``@remote`` **method needs a return type.** The app stops when the service is registered, and the error names
  the method. Annotate it with a model that has only the fields the browser may see. ``-> None`` sends nothing, and
  ``-> Any`` sends everything, as before.
* **Submitted choices are checked.** A form with a ``Select``, ``RadioGroup``, ``CheckboxGroup`` or ``Combobox`` is
  refused if it sends a value that the page did not offer (:ref:`offered-choices`). If a script of yours adds options
  in the browser, pass ``any_value=True`` to that control (``allow_custom=True`` to a ``Combobox``).
* **A quick second click can be refused.** An event runs the function and the row it was sent for, or nothing
  (:ref:`handler-identity`). A double click on "Follow" follows; it used to follow and unfollow. In ``--dev``, a warning
  names the lists that still need ``key=``.
* **New minimums**: FastAPI 0.133, Starlette 1.3.1, pydantic 2.7, cryptography 50 (``rational[crypto]``) and httpx2 2.12
  (``rational[testing]``). ``rational[testing]`` no longer installs ``httpx``: add it if your tests import it.

What your visitors see:

* **An event that fails shows a notice.** When a handler raises, a ``@limit`` refuses or the server cannot be
  reached, the browser runtime shows the message at the bottom of the window. If your app already shows it, from
  a listener of its own for ``rw:error`` or ``rw:offline``, visitors now see it twice: call
  ``event.preventDefault()`` in that listener. :doc:`troubleshooting` has an example.

In your tests:

* Handler ids look different (``c1.3f09b1e.1~``) and change from one page view to the next. Read them from the page, as
  ``page.click("Save")`` does, instead of writing them down.

A page that is open while you upgrade, with ``page_snapshots=``, answers its first click with "This part of the page
changed; it has been refreshed", and works from then on.

Version 0.7.0a1
---------------

From 0.6.2a1. A security review, two new components, a job store in SQL, and no renamed API. **Upgrade if visitors can
sign in to your app**: ``CHANGELOG.md`` lists what an attacker could do before, under Security.

Check your deployment:

* **nginx.** If your configuration has ``proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;``, as
  the recipe of :doc:`howto/proxy` had, change it to ``$remote_addr``. The old line passes on what the visitor
  wrote, so anyone could choose the address that rate limits count.
* **Migrations.** In ``migrations/env.py``, take the engine from ``db.migration_engine()``, as a newly generated
  file does: it connects with the database's own options (TLS, credentials) (:ref:`migrations`).
* **The secret key.** One under 32 bytes, in ``secret_key``, ``old_secret_keys`` or their environment variables,
  now stops the app when it is created. The app used to start and fail at the first page that signed something.
  Make one with ``python -c "import secrets; print(secrets.token_urlsafe(32))"``.
* **Your sign-in code**, if it began as the recipe of :doc:`howto/signin`: compare it with the recipe now. It
  keeps ``Accounts.session_stamp`` in the session, so that a new password signs out the other browsers, and limits
  attempts per account as well as per address. With "sign in with", check ``email_verified`` before you attach a
  provider's identity to an existing account (:doc:`batteries/oauth`).

What visitors notice, once:

* **Signed and encrypted cookies are read as missing**, because they are now sealed for the cookie's name. A
  visitor sets that preference again. The session cookie is not affected.
* **Reset and sign-in links sent before the upgrade no longer work.** They ask for a new one.

Things that now behave differently:

* **``login()`` as another user empties the session** of what the first user had in it. What an anonymous
  visitor had, such as a cart, stays.
* **A ``disabled`` element has no handler.** A test that calls the handler of a disabled button must enable it.
* **Fields keep what the visitor typed** when something else in the component changes. If you counted on that
  to empty a field after a click, hold its value in a ``State`` and set it to ``""``, or use ``js.set_value("", ...)``.
  A submitted form still shows what the server renders.
* **A form sent twice with the same values** before the first answer is handled once.
* **In a client component, a dict among the children is a ``TypeError``**, as on the server.
* **``Style`` and ``Theme`` refuse values with an unclosed quote or bracket.**
* **A message to several recipients** goes out with each address checked on its own: pass a list, not one text
  with commas.
* **``ModelForm``** gives ``None`` for an optional number, date or choice left blank, where it gave a validation
  error.
* **``ModelForm`` gives ``False`` for an unticked box** whose field defaults to ``True``. It gave ``True``, so nobody
  could opt out: if you have such a form, what it stored as ``True`` may not be what the visitor chose.
* **In the admin panel, the form to add a row ticks a boolean** whose column defaults to true. It was saved as
  false unless somebody ticked it: look for rows added there.
* **``submit()`` of the test client sends the boxes that the page shows ticked.** Pass ``{"news": False}`` in a test
  that wants one unticked.
* **Scripts, styles and WebAssembly files in ``LocalStorage`` and ``S3Storage``** are downloaded
  (``application/octet-stream``) and not run.
* **A two-factor account takes 20 codes an hour** (``attempts_per_hour=``), and a person keeps the 20 devices
  that subscribed to notifications last.

For code that plugs into the framework: a job store may have an ``async renew(record, until)``, which keeps the
lease of a job that runs longer than ``lease``. A store without it works as before, and such a job may run twice.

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
