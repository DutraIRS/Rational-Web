Running more than one worker: a checklist
=========================================

A :term:`worker` is one process running your app. By default a worker keeps everything in its own
memory: sessions, the :term:`page views <page view>`, rate-limit counts, queued jobs. That is right for one
process. When you run several (``--workers 4``, a few containers behind a load balancer), anything a
visitor's next request needs must be somewhere every worker can read it, or some requests land on a worker
that has never heard of them.

Go through the list top to bottom. Each line says what it is for, what to do and what happens if you skip
it. :doc:`/running` explains the stores in more detail.

The setup, in one file
----------------------

This file wires every piece below to one Redis server. ``rational[redis]`` installs the client
(``pip install "rational[redis]"``).

.. literalinclude:: code/workers.py
   :language: python
   :caption: workers.py
   :start-at: import os

The checklist
-------------

1. The secret key: the same in every worker
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Signed cookies, form checks, checkout links and the links in account emails are signed with the app's
secret. Every worker must have the same one: set ``RATIONAL_SECRET_KEY`` in the environment of all of
them (``App(secret_key=...)`` works too). In production the app refuses to sign without one. Skip it and
a link signed by one worker is rejected by the next. To change the key without signing everyone out,
use ``old_secret_keys`` (:doc:`/batteries/secrets-and-cookies`).

2. The session store
~~~~~~~~~~~~~~~~~~~~

``App(session_store=PersistentSessionStore(driver))`` keeps sessions in Redis (or Postgres, with
``SQLSessionDriver``). Each request reads its session from the store and writes it back only if it
changed. Skip it and a login on worker A is unknown to worker B: visitors are signed out at random, and
every restart signs everyone out. Keep session values JSON-compatible, give the store the same ``ttl`` as
``App(session_ttl=...)``, and assign values instead of changing them in place
(``session["cart"] = [*cart, item]``), because in-place changes are not detected.

3. Page snapshots
~~~~~~~~~~~~~~~~~

``App(page_snapshots=driver)`` saves the state of each page view after every event, so a worker that
receives an event for a page view it does not hold rebuilds it. Skip it and that event gets HTTP 410
("This page expired") and the browser reloads, whenever a request reaches another worker, and after
every restart or deploy. Rebuilding runs ``mount()`` again, so keep it idempotent; only JSON-compatible
state comes back. It needs line 2: a page is rebuilt only for the session that owns it.

4. The rate limiter's store
~~~~~~~~~~~~~~~~~~~~~~~~~~~

``app.limiter = Limiter(driver)`` makes ``@limit`` and the new-visitor limit
(``Limits.new_visitor_pages``) count across workers. Skip it and each worker counts on its own, so a
limit of ``"5/minute"`` becomes five per minute per worker. Two limits stay per worker either way and
need nothing from you: the event rate limit (``Limits.event_burst`` and ``event_rate``), which sits in each
worker's memory with the session it is counting, and the size of the pools of page views.

5. The bus
~~~~~~~~~~

``App(bus=RedisBus(url=...))`` carries messages between workers. Two features use it: ``live_session=True``
(a session change on one worker updates the pages other workers hold) and :class:`~rational.Socket`
rooms (``publish()`` reaches the room on every worker). Skip it and they work only among the
visitors one worker serves. Delivery is best effort and at most once.

6. Jobs
~~~~~~~

``Jobs(app, store=RedisJobStore(url=...))``. The default store is the worker's memory: a job queued on
one worker is lost if it stops, is run by that worker only, and a schedule (``@jobs.every(...)``) runs
once *per worker*. With the Redis store, workers share one queue and each schedule runs on one worker at a
time. Jobs are delivered at least once: a job cut off by a crash or a deploy runs again, so write them to be
safe to run twice. Give the mailer ``jobs=`` so that a failed email is retried.

7. Account links
~~~~~~~~~~~~~~~~

:class:`~rational.accounts.Accounts` remembers which sign-in links were used and which emails it sent
recently, so a link works once on every worker. It does this in the app's persistent session store
(line 2) unless you pass ``Accounts(store=...)``: a key-value store such as ``RedisSessionDriver``, not a
job store. With sessions in memory it remembers per worker, and a link can be used once on each.

8. The database, and migrations
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Point every worker at the same database. Run migrations once, as a step of the deploy
(``python -m rational db upgrade app.py``), not from every worker. If you call ``await app.db.upgrade()``
at startup, use a lock or a single process, because workers start at the same time.

9. Sticky sessions: do you need them?
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

*Sticky* routing sends every request of one visitor to the same worker. With lines 1 to 3 you do not
need it for correctness: any worker can serve any event. It is still worth having, for two reasons:

* **Speed.** Without it, a worker that holds an older copy of a page view than the browser has seen
  rebuilds it from the snapshot, and every event pays one extra read and write to the store.
* **Pushes.** A push stream talks to the one worker that holds it. If you use ``run_task`` or ``Suspense``
  and a different worker handles the page's events, that worker's updates do not reach the stream. Pages
  with background tasks need sticky routing. (Changes to *session* data do cross workers, through the bus.)

In the :doc:`load test </benchmarks>`, sticky routing let two workers answer about half as many clicks again, with a
third less memory: a page view is not held by both. With ``App(websocket=True)`` there is a third reason: a WebSocket
that reaches the other worker is refused, and the browser takes server-sent events instead.

With nginx, ``ip_hash;`` in the ``upstream`` block gives you sticky routing by visitor address. Do not
route by the ``rw_sid`` cookie: signing in or out gives the session a new id, which would move the
visitor to another worker. If two workers handle events for one page view at the same moment, one wins and
the other is answered with a reload (HTTP 409).

10. Everything the framework does not share
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Files are not shared. ``app.static`` serves a folder from each worker's disk, so put them in the image, and
store uploaded files in object storage or a volume all workers mount. Anything you keep in a module
variable, a global ``dict`` or ``lru_cache`` exists once per worker.

How to start more workers
-------------------------

The app must be importable by name, so that each worker can load it:

.. code-block:: console

   $ python -m rational workers:app --prod --workers 4 --app-dir .

or ``gunicorn workers:app -k uvicorn_worker.UvicornWorker -w 4`` (``pip install uvicorn-worker``). In
containers, run one process per container and start several containers. ``--workers N`` prints a reminder
if the app has no page snapshots.

.. _restart-without-a-gap:

Restarting without a gap
------------------------

A deploy stops the old process and starts the new one. ``--workers N`` restarts all of them at once, so for a second or
two nobody answers: nginx says 502 to who opens a page, and a click shows a notice. To avoid that, give each worker a
port of its own and restart one after the other, while the others answer:

.. code-block:: nginx

   upstream app {
       ip_hash;
       server 127.0.0.1:8001 max_fails=0;
       server 127.0.0.1:8002 max_fails=0;
   }

#. Start each worker on its port: ``python -m rational workers:app --prod --port 8001``, and the same with ``8002``.
#. To deploy, stop the first (it ends its live streams and finishes the open requests), start the new one, and wait until
   ``http://127.0.0.1:8001/_rational/ready`` answers 200.
#. Then do the same with the next.

``max_fails=0`` matters. Without it, nginx leaves a worker that refused a connection out for ten seconds. The first one
is then still left out when the second stops, and nobody answers for those seconds, although one worker is up. With it,
nginx asks the next worker at once. If the workers are on other *computers*, add ``proxy_connect_timeout 2s;``: one that is
gone does not refuse a connection, it lets it wait (for a minute, unless told otherwise).

This needs lines 1 to 3 of the checklist: a visitor whose worker stops goes on with another, which has to know their
session and their page. The old and the new version of the app run side by side for a moment, so the database has to
suit both: add a column in one deploy, and use it in the next. The exception is an upgrade of Rational Web itself: then
restart all of them together (:doc:`/upgrading`).

Check that it works
-------------------

With a Redis server running, start two workers as above, then:

#. Open the app, sign in, and reload a few times. You stay signed in on every reload, whichever worker
   answers (before line 2, you would be signed out about every other time).
#. Open a page that has a button, wait, and click it. Click again after restarting the workers (Ctrl+C, run the
   command again): the page keeps working, and the log shows ``page.resumed`` (without line 3 the page
   reloads with "This page expired").
#. Send six sign-in attempts in a minute to a ``@limit("5/minute")`` handler: the sixth is refused even
   though they went to different workers.

Next
----

* :doc:`proxy` puts nginx in front, with sticky routing and the headers.
* :doc:`/troubleshooting` explains the 410, 409, 403 and 429 answers you may meet while setting this up.
