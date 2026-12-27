Behind nginx and Docker Compose
===============================

This guide puts nginx in front of a Rational Web app with Docker Compose, and makes the live parts
work through it: server-sent events (and, optionally, WebSockets), the visitor's real address, secure
cookies and a sub-path. Everything here is a setting of the proxy or of the container; your app does not
change.

Why a proxy needs care
----------------------

Most of the app is plain HTTP. Three things are not:

* **Push streams.** A page that has background tasks, ``Suspense`` or live sessions keeps a long
  request open at ``/_rational/stream`` and receives updates as server-sent events. A proxy that
  buffers the response holds the updates back until its buffer fills.
* **WebSockets**, if you turn them on with ``App(websocket=True)`` or serve your own
  :class:`~rational.Socket` classes. A proxy only passes the handshake if it forwards the ``Upgrade``
  headers, and only keeps the connection if its timeouts are long enough.
* **Who is calling.** The app sees the proxy's address and ``http`` unless it is told what the proxy
  saw. That breaks per-visitor rate limits and makes cookies lose ``Secure``.

The app already helps: it answers the stream with ``X-Accel-Buffering: no`` (nginx obeys it), and
sends a comment every 15 seconds so that an idle stream is never silent for long.

What you need
-------------

* Docker with Compose, and an app you can run with ``python app.py --prod`` (the quickstart's is fine).
* The container image from :doc:`/running`, "Containers", saved as ``Dockerfile`` next to your app. If
  you use ``App(websocket=True)``, put ``rational[websockets]`` in its ``requirements.txt``.

The nginx configuration
-----------------------

Save this as ``nginx.conf``, next to the Dockerfile:

.. literalinclude:: code/nginx.conf
   :language: nginx
   :caption: nginx.conf

What each part does:

``proxy_set_header Host $http_host``
   Sends the host and port the browser typed. The app's WebSocket check compares the ``Origin`` header
   of the handshake with ``Host``, port included: with ``$host``, which drops the port, a site on
   ``:8080`` would be refused and fall back to server-sent events. It also puts the right host in the
   links and redirects the app builds.
``X-Forwarded-For`` and ``X-Forwarded-Proto``
   The visitor's address, and ``http`` or ``https``. With ``--prod`` the app uses them (see the
   next section) so that rate limits count the visitor, not nginx, and cookies get ``Secure`` over
   HTTPS.
``proxy_buffering off`` and ``proxy_read_timeout 1h`` on the stream
   Pass each event on as it arrives, and do not close the connection because nothing came for a
   minute. nginx's default timeout is 60 seconds.
``Upgrade`` and ``Connection``
   Pass a WebSocket handshake. The ``map`` at the top sets ``Connection`` to ``upgrade`` only for
   requests that ask for it. The ``/ws/`` part of the pattern is for your own sockets: change it to
   the paths your ``@app.socket(...)`` classes use. Idle WebSockets stay open because uvicorn pings
   every 20 seconds by default.
``client_max_body_size``
   nginx refuses bodies over 1 MiB with a 413 before the app sees them. The app's own limits are
   ``Limits.max_request_bytes`` and, for the files of a ``FileInput``, ``Limits.max_upload_bytes`` (10 MiB each): match
   nginx to the larger.

The Compose file
----------------

.. literalinclude:: code/compose.yaml
   :language: yaml
   :caption: compose.yaml

Create a ``.env`` file with ``RATIONAL_SECRET_KEY=...`` (see :doc:`/batteries/secrets-and-cookies`; Compose
refuses to start without it), then:

.. code-block:: console

   $ docker compose up --build

Open http://localhost. Three settings are worth a second look:

``FORWARDED_ALLOW_IPS``
   In ``--prod`` the app trusts ``X-Forwarded-*`` headers only from the addresses listed here, ``127.0.0.1``
   by default. nginx is another container, with another address, so without this setting the app ignores
   its headers. Every visitor then shares one rate limit (including the new-visitor limit, which
   answers 429 past 60 first page views a minute from one address) and cookies lose ``Secure``. ``"*"``
   trusts every caller, which is only safe when nobody but the proxy can reach the app *and* the proxy
   replaces ``X-Forwarded-For``. Here the port is ``expose``\ d to the Compose network, not published to the
   host, and ``nginx.conf`` sends ``$remote_addr``. With nginx's ``$proxy_add_x_forwarded_for`` instead, whatever
   address the visitor wrote in the header would come first and be believed: a new one per request, and no
   limit on sign-in attempts or uploads ever counts. If the app's port is reachable by others, list the
   proxy's address or network instead (``172.18.0.0/16``). Behind a CDN, nginx's own visitor is the CDN: use
   its ``realip`` module (``set_real_ip_from``, ``real_ip_header``) so that ``$remote_addr`` is the visitor again.
``stop_grace_period``
   When told to stop (``docker stop``, ``docker compose down``), the app ends its live streams at once, gives
   other open requests 30 seconds, runs your ``on_shutdown`` hooks and exits. Docker's default is to kill
   it after 10 seconds.
``RATIONAL_ENV: production``
   Makes ``python app.py`` choose ``--prod`` when no mode is given.

Check that it works
-------------------

Run a page with something that changes without a click. This clock updates once a second, over the
stream:

.. code-block:: python

   import asyncio
   from datetime import datetime

   from rational import App, Component, Page, State, Text

   app = App(title="Clock")  # add websocket=True to try WebSockets

   class Clock(Component):
       now = State("")

       async def mount(self):
           self.run_task(self.tick)

       async def tick(self):
           while True:
               self.now = datetime.now().strftime("%H:%M:%S")
               await asyncio.sleep(1)

       def render(self):
           return Text(self.now)

   @app.page("/")
   class Home(Page):
       def render(self):
           return Clock()

Open it through nginx, and open the browser's developer tools on the Network tab:

* The clock ticks every second, not in bursts: the stream is not buffered.
* ``stream?page=...`` stays pending and shows a message every second (with ``websocket=True``, a
  request called ``ws?page=...`` with status 101 does instead).
* Leave the tab open for a few minutes: the clock keeps ticking, so the timeouts are long enough.

Under a sub-path
----------------

To serve the app at ``https://example.com/shop/``, strip the prefix in nginx and tell the app about it:

.. code-block:: nginx

   location /shop/ {
       proxy_pass http://app:8000/;      # the trailing slash removes /shop from the path
       proxy_set_header Host $http_host;
       proxy_set_header X-Forwarded-For $remote_addr;
       proxy_set_header X-Forwarded-Proto $scheme;
       proxy_set_header Upgrade $http_upgrade;
       proxy_set_header Connection $connection_upgrade;
   }

Give the stream and WebSocket locations the same prefix (``location = /shop/_rational/stream``, ``location ~
^/shop/(_rational/ws|ws/)``), and start the app with ``--root-path``:

.. code-block:: yaml

   app:
     command: ["python", "app.py", "--prod", "--root-path", "/shop"]

The app then puts ``/shop`` in the links and URLs it writes: root-relative ``href="/about"`` and
``src="/static/logo.svg"`` in your pages become ``/shop/about`` and ``/shop/static/logo.svg``, so
write them as if the app were at ``/``. Absolute URLs, relative ones and fragments are left as they
are. It also works if nginx does not strip the prefix. Sockets of your own still take the path you
registered in ``@app.socket``, so the browser connects to ``/shop`` plus that path.

Several app containers
----------------------

Put them behind an ``upstream`` block in nginx (``docker compose up --scale app=3`` gives Compose's DNS name
``app`` three addresses, which nginx resolves once at start). Page views live in the memory of one
container, so before you do, read :doc:`workers`: it lists what to share, and when ``ip_hash;`` in the
``upstream`` block (sticky routing) is worth having.

When something is wrong
-----------------------

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - You see
     - Look at
   * - Live updates arrive late or in bursts
     - Buffering. Is ``proxy_buffering off`` on ``/_rational/stream``? A CDN or another proxy in front of
       nginx may buffer too.
   * - Updates stop after about a minute
     - ``proxy_read_timeout`` (60 s by default) on the stream or WebSocket location.
   * - ``App(websocket=True)`` but the browser shows ``stream`` and not ``ws``
     - The handshake was refused. Is ``Host`` sent as ``$http_host``, and are the ``Upgrade`` headers
       set? Is ``websockets`` installed in the image? The page works either way, over events and streams.
   * - HTTP 429 for many visitors, or the log shows one client address
     - ``FORWARDED_ALLOW_IPS`` does not include the proxy (:doc:`/troubleshooting`, "HTTP 429").
   * - Cookies lack ``Secure`` on an HTTPS site
     - ``X-Forwarded-Proto`` is not sent, or the proxy's address is not in ``FORWARDED_ALLOW_IPS``.
   * - 413 on an upload
     - ``client_max_body_size``.
   * - 502 right after ``docker compose up``
     - The app is not listening yet; look at ``docker compose logs app``.
   * - Everyone is signed out after a deploy
     - Sessions are in memory (:doc:`workers`).

Next
----

:doc:`workers` is the checklist for more than one process. :doc:`/running` covers every other way to run
the app, including systemd with a Unix socket.
