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
