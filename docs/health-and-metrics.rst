Health checks and metrics
=========================

An orchestrator (Kubernetes, Docker, a load balancer) needs two answers from a running app: *is the
process alive?* and *can it serve right now?* A monitoring system (Prometheus) wants numbers. This page
covers both.

Health checks
-------------

Every app answers two routes. They need no setup.

``/_rational/live``
   Liveness: the process answers. It looks at nothing else, so a database that is down does not make the
   orchestrator restart a healthy process.

``/_rational/ready``
   Readiness: the app can serve. It checks what the app is configured with, all at once:

   ==================  ==============================================================================
   ``database``        ``SELECT 1``, when the app has a ``database``
   ``session_store``   a round trip to the store of a ``PersistentSessionStore``
   ``bus``             a ``PING`` to Redis for a ``RedisBus``; nothing for a ``MemoryBus``
   ``page_snapshots``  the store given to ``page_snapshots=``, when there is one
   ``rate_limiter``    the store of ``app.limiter``, unless it is in memory
   ==================  ==============================================================================

   plus every check you register (below). It answers 200 when all pass and **503** when one fails, and
   503 while the server is stopping, so that no new requests are sent to a process that is leaving.

.. code-block:: console

   $ curl -i localhost:8000/_rational/ready
   HTTP/1.1 503 Service Unavailable
   {"status":"unavailable","checks":{"session_store":"ok","database":"failed"}}

Both answer ``GET`` and ``HEAD``, create no session, set no cookie and are never cached. Point a
Kubernetes probe at them:

.. code-block:: yaml

   livenessProbe:
     httpGet: {path: /_rational/live, port: 8000}
   readinessProbe:
     httpGet: {path: /_rational/ready, port: 8000}
     periodSeconds: 5

Your own checks
~~~~~~~~~~~~~~~

Register a function with ``@app.health.check``. It passes unless it raises or returns ``False``. It
may be ``async def`` or a plain function (which runs in a thread, so it may block):

.. code-block:: python

   @app.health.check
   async def search_index() -> None:
       await index.ping()

   @app.health.check(name="queue", timeout=0.5)       # a name of your own, and a shorter limit
   async def queue_is_reachable() -> bool:
       return await broker.is_connected()

A custom session store or bus can offer an ``async def ping()``; the app calls it when it has one.

What the probe never says
~~~~~~~~~~~~~~~~~~~~~~~~~

Anyone who can reach the route can read its body, so the body holds only the name of each check and
``ok`` or ``failed``. The reason (the exception, a host name, a connection string) goes to the
``rational`` log at ``WARNING``, in full the first time a check fails, and again at ``INFO`` when it passes
again. While it keeps failing, further failures are logged at ``DEBUG`` only: probes come every few seconds.

A dependency that hangs cannot hang the probe. Each check has a limit of two seconds
(``app.health.timeout = 1.0`` changes it; ``timeout=`` on one check overrides it) and counts as failed
past it. The answer is kept for one second (``app.health.cache_seconds``) and callers who arrive
meanwhile share it, so a crowd of callers makes the app query its dependencies once a second, not once per
request. Expose the routes to the orchestrator, not to the internet, if you would rather not show the
names of your checks.

Prometheus metrics
------------------

Metrics are off until you ask for them. ``Metrics(app, token=...)`` adds ``GET /metrics``, in the
Prometheus text format. No ``prometheus_client`` package is needed.

.. code-block:: python

   import os
   from rational import App, Metrics

   app = App()
   metrics = Metrics(app, token=os.environ["METRICS_TOKEN"])    # app.metrics is the same object

.. code-block:: yaml

   scrape_configs:
     - job_name: shop
       authorization: {credentials_file: /etc/prometheus/shop-token}   # sent as "Authorization: Bearer ..."
       static_configs: [{targets: ["shop:8000"]}]

.. important::

   **Do not expose** ``/metrics`` **to the internet without a token.** It lists your routes and shows
   your traffic, your error rate and how many people are online. Give ``Metrics`` a ``token`` (it is
   compared in constant time; a missing or wrong one gets 401), or keep the route inside your network with
   a firewall or a reverse proxy rule. Without a token the app logs a warning at start-up, except in
   development. The route sets no cookie and creates no session. Use a long random token
   (``python -c "import secrets; print(secrets.token_urlsafe(32))"``) and send it only over HTTPS, or over
   a private network.

What the app counts
~~~~~~~~~~~~~~~~~~~

==========================================  =================================  ============================================================
Metric                                      Labels                             What it counts
==========================================  =================================  ============================================================
``rational_http_requests_total``            ``method``, ``route``, ``status``  HTTP requests answered
``rational_http_request_duration_seconds``  ``method``, ``route``, ``status``  how long they took (histogram)
``rational_events_total``                   ``outcome``                        events from the browser: ``ok``, ``rejected`` (invalid input, no permission, rate limit) or ``failed``
``rational_event_duration_seconds``         none                               how long event handlers took
``rational_page_views``                     ``pool``                           live page views in memory: ``main`` or ``new`` (first-time visitors)
``rational_push_connections``               none                               open streams (server-sent events or WebSocket)
``rational_jobs_total``                     ``job``, ``outcome``               job runs: ``succeeded``, ``retried`` or ``failed``
``rational_rate_limit_refusals_total``      ``limit``                          requests refused by a rate limit: ``ip``, ``user``, ``session`` or ``events``
==========================================  =================================  ============================================================

Every label has a bounded set of values. ``route`` is the route *template*, as you wrote it
(``/users/{user_id}``), never the path of the request (``/users/123``). A request that matched no route is
``unmatched`` and one answered by a mounted app (``app.static``) is ``mount``, so that nobody can make
the process hold a new series by asking for ``/random-1``, ``/random-2``, and so on. ``method`` is one of the
standard ones or ``OTHER``. Query strings, headers and cookies are never labels. The ``route`` is also a field
of the ``http.request.completed`` log record.

Your own metrics
~~~~~~~~~~~~~~~~

.. code-block:: python

   orders = metrics.counter("shop_orders_total", "Orders placed.", labels=("status",))
   checkout = metrics.histogram("shop_checkout_seconds", "Time to check out.", buckets=(0.1, 0.5, 1, 5))
   stock = metrics.gauge("shop_items_in_stock", "Items in stock.")

   orders.inc(status="paid")
   checkout.observe(0.42)
   stock.set_function(lambda: warehouse.count())     # read when Prometheus scrapes

A *counter* only goes up, a *gauge* goes up and down, and a *histogram* counts observations in buckets
(each ``le`` bucket holds those up to that value; ``+Inf``, ``_sum`` and ``_count`` come with it). Asking
for a name again returns the metric you made; asking with other labels, another kind or other buckets is
a ``ValueError``. Name counters ``..._total`` and give times in seconds, as Prometheus convention has it.

.. warning::

   Never use something a visitor chooses as a label value: a name, an e-mail address, a path, a search
   term. Every distinct value is a new time series that lives in memory until the process stops, and an
   attacker can make millions. Use a fixed set (``status="paid"``). A metric stops adding series at
   ``max_series`` (1000 by default), logs a warning once and drops the rest, but treat that as a safety net.

Several workers
~~~~~~~~~~~~~~~

Each worker process keeps its own numbers and answers ``/metrics`` with its own. When ``--workers 4`` puts
four processes behind one port, every scrape reaches one of them at random: the counters appear to jump up
and down, and ``rate()`` makes nonsense of them. Do one of these:

* Run one worker per container or instance and scrape each one (the usual way in Kubernetes, where each pod
  is a target). Rational Web keeps page views in the memory of one worker anyway.
* Give each worker its own port and list every port as a target.

A counter starts again from zero when a worker restarts, which ``rate()`` and ``increase()`` handle. The
gauges (``rational_page_views``, ``rational_push_connections``) describe the worker that answered. The
framework does not merge the workers' numbers (Prometheus's "multiprocess mode"); add them up in
Prometheus with ``sum by (route) (rate(rational_http_requests_total[5m]))``.
