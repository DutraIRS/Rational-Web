The App object
==============

``App`` is the root of every Rational Web program. You create one, register pages and services on it, and
run it. It is also an ASGI application, so ``uvicorn module:app`` serves it.

.. code-block:: python

   from rational import App

   app = App(title="Shop", theme="soft", database="sqlite+aiosqlite:///shop.db")

Every argument has a default, and every argument is keyword-only. This page lists them all, by topic, with
the default of each and the page that explains it in depth. A name that is not in the list raises a
``TypeError``. The generated reference of the class is in :doc:`api`.

The ``rational`` command and the flags of ``app.run()`` are on :doc:`cli`.

The app's identity
------------------

``title`` (default ``"Rational App"``)
   The title of every page that does not set its own, the title of the generated API docs and the title of
   error pages. A page's ``title`` attribute wins. See :doc:`components`.

``description`` (default ``None``)
   The description in the generated API docs (:doc:`services`).

``version`` (default ``"0.1.0"``)
   The version in the generated API docs. It is the version of your app, not of Rational Web.

``favicon`` (default ``None``)
   The icon link of every page. A string is the URL of the icon. ``None`` writes an empty icon, so the browser
   does not ask for ``/favicon.ico``. ``False`` writes no icon link at all. A page can set its own ``favicon``.
   See :doc:`components`.

Pages and routing
-----------------

Pages are registered with ``@app.page(path)``, not with an argument. These arguments change how they behave.

``login_path`` (default ``None``)
   Where a visitor who is not signed in is sent by a page with ``auth="required"``, as ``/login?next=...``.
   Without it, such a page answers 401. See :doc:`howto/signin` and :doc:`roles`.

``client_nav`` (default ``False``)
   Links to pages of your own site swap the page in place, with no reload. See "Client-side navigation" in
   :doc:`running` and :doc:`howto/routing`.

``view_transitions`` (default ``False``)
   Animates changes between pages with the browser's view transitions, on full loads (in browsers that support
   them) and with ``client_nav``. See :ref:`view-transitions`.

``api_only`` (default ``False``)
   Serves ``@remote`` services and your endpoints, and the health checks: no pages, no runtime script, no event or
   stream endpoints. ``@app.page`` then raises a ``TypeError``, and ``websocket`` is ignored. See "API-only apps and a
   static front end" in :doc:`running`.

``error_page`` (default ``None``)
   A ``Page`` class that answers instead of the small fixed error page, so a 404, a 403 or a 500 keeps the
   site's header, navigation and theme. It takes the message as an annotated ``message: str`` prop, and its
   ``status`` attribute holds the HTTP status (set for it, and shown with ``self.status``)::

      class ErrorPage(Page):
          message: str

          def render(self):
              return Header(..., Main(Text(self.message), ...))

      app = App(error_page=ErrorPage)

   If rendering it fails, the fixed page answers instead. A page at ``/404.html`` is a static export's
   404 only; live 404s always go through this.

Services and the API
--------------------

``api_prefix`` (default ``"/api"``)
   The URL prefix of ``@remote`` methods. A leading slash is added if you leave it out. See :doc:`services`.

``api_docs`` (default ``True``)
   Serves Swagger UI at ``{api_prefix}/docs`` and the OpenAPI document at ``{api_prefix}/openapi.json``.
   ``False`` turns both off.

``cors_origins`` (default ``()``)
   Browser origins that may call the API prefix from another site, and only the API prefix. Give a list of
   origins, or ``["*"]`` on its own for a public API; mixing ``"*"`` with other origins raises a
   ``ValueError``. Cookies are never sent cross-origin. See :doc:`running`.

``sync_handlers`` (default ``"loop"``)
   Where synchronous handlers run: ``"loop"`` runs them on the event loop, ``"thread"`` in a worker thread. Any
   other value raises a ``ValueError``. ``@threaded`` decides for one handler. See :doc:`concurrency`.

Database and storage
--------------------

``database`` (default ``None``)
   A URL (``"sqlite+aiosqlite:///app.db"``, ``"postgresql+asyncpg://..."``) or a ``Database`` object. The app
   then has ``app.db``, and closes it when it stops. See :doc:`services`.

``storage`` (default ``None``)
   Where uploaded files go: ``LocalStorage("folder")`` or ``S3Storage(...)``. A page with a ``FileInput`` fails
   to render without it. See :doc:`uploads`.

Styling
-------

``theme`` (default ``"modern"``)
   A preset (``"modern"``, ``"minimal"``, ``"soft"``, ``"professional"``, ``"retro"``, ``"eink"``,
   ``"8bit"``, ``"vaporwave"``) or a ``Theme``. ``None`` leaves out the theme and reset stylesheet, for a site with its
   own CSS. See :doc:`styling`.

``root_style`` (default ``None``)
   A ``Style`` for ``<html>`` itself, on every page: the window's scrollbar, or the room a sticky header needs.
   A page can add to it. See :ref:`root-style`.

``theme_mode`` (default ``"system"``)
   ``"system"`` follows the visitor's operating system; ``"light"`` and ``"dark"`` fix the mode. A visitor's own
   choice, made with ``js.toggle_theme()``, is kept in a cookie. See :doc:`styling`.

``breakpoints`` (default ``None``)
   Your own viewport breakpoints, a mapping of names to ``Breakpoint``. ``None`` keeps the built-in names
   (``mobile``, ``tablet``, ``desktop``, ``sm`` and so on). See :doc:`styling`.

``containers`` (default ``None``)
   The same for container query sizes (``compact``, ``regular``, ``wide`` by default). See :doc:`styling`.

``adapter`` (default ``None``)
   A CSS framework adapter such as ``bootstrap()`` or ``tailwind()``, which adds its stylesheets and scripts.
   An adapter that needs inline styles cannot be combined with ``csp=True``. See :doc:`styling`.

``fonts`` (default ``()``)
   The files of fonts, as ``FontFace`` objects, so that a theme or a ``Style`` can name them. See :ref:`own-fonts`.

``stylesheets`` and ``scripts`` (default ``()``)
   Extra stylesheets and scripts for every page: URLs, or ``Asset`` objects when you want an integrity hash. They
   come after the adapter's. See :doc:`styling`.

Language
--------

``lang`` (default ``"en"``)
   The language of the app when it has no ``i18n``: the ``<html lang>`` of pages and of emails, and what
   ``context.locale`` answers. With ``i18n``, the language is negotiated per visitor. See :doc:`i18n`.

``i18n`` (default ``None``)
   An ``I18n`` object with your translations. Without one, the app is not translated; the framework's own
   messages stay English. See :doc:`i18n`.

Security and sessions
---------------------

``secret_key`` (default ``None``)
   The secret that signs cookies, form checks and links. ``None`` reads ``RATIONAL_SECRET_KEY``. In ``--dev`` a
   temporary key is made up if there is none; in production the app refuses to sign without one. A key under 32
   bytes is a ``ValueError`` when the app is created. Every worker needs the same key. See
   :doc:`batteries/secrets-and-cookies`.

``old_secret_keys`` (default ``()``)
   Earlier keys that still verify, newest first, so a key change signs nobody out. An empty value reads the
   comma-separated ``RATIONAL_OLD_SECRET_KEYS``. See :doc:`batteries/secrets-and-cookies`.

``secure_cookies`` (default ``None``)
   Whether cookies carry the ``Secure`` flag. ``None`` sets it when the request came over HTTPS. ``True`` on a
   site served over plain HTTP loses the visitor's session. See :doc:`troubleshooting`.

``csp`` (default ``False``)
   Sends a ``Content-Security-Policy`` that allows no inline script. See :doc:`security`.

``hsts`` (default ``None``)
   Seconds for which browsers use only HTTPS for this site after a visit (``Strict-Transport-Security``), such as
   ``31_536_000``, or the whole header as text. It cannot be taken back before it expires. See :doc:`security`.

``session_store`` (default ``None``)
   Where sessions are kept. ``None`` is memory, so a restart signs everyone out. A ``PersistentSessionStore``
   shares them between workers and restarts. See "Sessions across workers and restarts" in :doc:`running`.

``session_ttl`` (default ``86400``)
   Seconds a session lasts from when the browser got it, however much it is used, and the life of the session cookie:
   one day. Give a persistent store the same value. See :doc:`running`.

Limits
------

``limits`` (default ``None``, which is ``Limits()``)
   How many page views the server holds, how big a request or an upload may be, how often events and uploads are
   allowed, and how long a handler may run. See :doc:`security` and ``Limits`` in :doc:`api`.

Live pages and several workers
------------------------------

``websocket`` (default ``False``)
   Pushes page updates over a WebSocket instead of server-sent events. The browser falls back to server-sent
   events if the socket cannot open. See :doc:`concurrency`.

``fine_patches`` (default ``True``)
   Updates the page with the smallest change that works (a text edit, an attribute, a small subtree). ``False``
   always sends whole components. See :doc:`design`.

``live_session`` (default ``False``)
   Tabs of one browser update at once when session data changes. With a ``bus`` and a persistent session store,
   this works across workers. See :doc:`concurrency` and :doc:`running`.

``bus`` (default ``None``)
   A ``RedisBus`` or ``PostgresBus`` that carries messages between workers: live sessions, socket rooms. See
   :doc:`howto/workers`.

``page_snapshots`` (default ``None``)
   A key-value store (``RedisSessionDriver``, ``SQLSessionDriver``) where each page's state is saved after every
   event, so any worker, or a restarted one, can rebuild the page. See "Resumable pages" in :doc:`running` and
   :doc:`howto/workers`.

``page_snapshot_ttl`` (default ``86400``)
   Seconds a snapshot is kept: one day. A page nobody has used yet keeps its snapshot for one hour. See
   :doc:`running`.

``debug`` (default ``None``)
   Debug mode: readable error pages and the live-reload script. ``None`` follows the mode the app was started
   in, and ``python app.py --dev`` and ``--prod`` set it either way when they start the server. It matters when
   another server runs the app (``uvicorn app:app``): keep it off in production. See :doc:`running`.

What you set after creating the app
-----------------------------------

Some settings are methods or attributes, because they take code:

* ``@app.page``, ``@app.service``, ``@app.socket`` and ``app.include(router)`` register what the app serves.
* ``app.endpoint(path, methods=..., csrf=...)`` registers a plain HTTP endpoint for callers that are not
  this app's browser (a one-click unsubscribe, a webhook). See :doc:`services`.
* ``@app.on_startup``, ``@app.on_shutdown`` and ``@app.on_error`` register hooks.
* ``@app.authenticate`` says who is calling, and ``@app.roles`` where roles come from (:doc:`roles`).
* ``app.static(url, folder)`` serves a folder.
* ``app.csp_sources`` adds origins to the policy that ``csp=True`` sends (:doc:`security`).

They are in the ``App`` entry of :doc:`api`.
