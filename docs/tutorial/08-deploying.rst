8. Deploying
============

The same ``app.py`` runs in production:

.. code-block:: console

   $ python app.py --prod

Production mode serves everything from one origin: your pages at ``/``, the JSON API under
``/api`` (with Swagger UI at ``/api/docs``) and Rational's own assets under ``/_rational``. It
turns off debug output, listens on ``$HOST`` and ``$PORT``, and trusts ``X-Forwarded-*``
headers from the proxies listed in ``$FORWARDED_ALLOW_IPS`` (by default only ``127.0.0.1``, a
proxy on the same machine).

Point the database at a real server through the environment:

.. code-block:: console

   $ DATABASE_URL="postgresql+asyncpg://user:pass@db/guestbook" python app.py --prod

A container image:

.. code-block:: dockerfile

   FROM python:3.13-slim
   WORKDIR /srv
   RUN pip install --no-cache-dir "rational[db]" asyncpg
   COPY . .
   ENV RATIONAL_ENV=production
   CMD ["python", "app.py", "--prod"]

Installing the packages before copying the code lets Docker reuse them when only the code changes. A project
made by ``rational new`` lists them in ``requirements.txt``; "Containers" in :doc:`../running` shows that
version.

.. important::

   Live page state is kept in the server's memory. Run one process per container, or use sticky
   sessions or page snapshots when you run several.

   When the reverse proxy runs elsewhere (another container, a load balancer), set
   ``FORWARDED_ALLOW_IPS`` to its address. Otherwise the app ignores the proxy's headers: every
   visitor seems to come from the proxy, so they all share one rate limit, and cookies lose the
   ``Secure`` flag.

:doc:`../running` covers the other options: any ASGI server, ``python -m rational``,
mounting inside an existing FastAPI app, sub-paths behind a proxy and Content Security Policy.
Every app also answers ``/_rational/live`` and ``/_rational/ready``, the probes a load balancer or an
orchestrator asks (:doc:`../health-and-metrics`). The flags of ``--prod`` (``--host``, ``--port``,
``--workers``, ``--root-path``) are on :doc:`../cli`.

:doc:`../deploy/index` puts a guestbook like this one online on AWS, Azure or Google Cloud, with its database and with
a deploy after every push.

That's it: you built, tested and shipped a full-stack app in Python.

Next: the Guide pages go deeper on each part you used: :doc:`../components`, :doc:`../events`,
:doc:`../styling`, :doc:`../services`, :doc:`../testing` and :doc:`../running`. For finished programs to
read, see the :doc:`../examples/index`, from a CV site to a marketplace. If an app of yours must grow past one
process, :doc:`../howto/workers` is the checklist.
