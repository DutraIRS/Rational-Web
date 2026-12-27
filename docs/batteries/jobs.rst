Background jobs
===============

Work that should not hold up a request (emails, reports, calls to slow services) goes to a job.
:class:`~rational.jobs.Jobs` runs them on workers inside the app's processes, retrying failures
with growing delays::

    from rational.jobs import Jobs, RedisJobStore

    jobs = Jobs(app)                          # in memory: lost on restart, one process
    jobs = Jobs(app, store=RedisJobStore(url="redis://localhost:6379/0"))  # shared, kept

    @jobs.job(retries=5)
    async def send_receipt(order_id: int) -> None:
        ...

    await send_receipt.enqueue(42)            # returns at once
    await send_receipt.enqueue_in(3600, 42)   # in an hour

    @jobs.every(hours=24)                     # at midnight UTC, on one worker
    async def purge_old_carts() -> None:
        ...

Arguments are stored as JSON (numbers, strings, lists, dicts, Pydantic models) and validated
against the function's annotations when the job runs. A wrong number or name of arguments fails at ``enqueue``.
A plain ``def`` job runs in a worker thread. Delivery is *at least once*: a job cut off by a crash
or a deploy runs again after its lease (5 minutes by default), so a job should be safe to run
twice. A job that is still running renews its lease, however long it takes (a store of your own needs a
``renew`` method for that, see :class:`~rational.jobs.JobStore`). A schedule runs at the start of each
interval, as with cron: starting the app does not run it, and a moment when no worker is up is skipped. If the store goes away, workers and schedules
log it and keep trying. In tests, ``await jobs.run_pending()`` runs everything that is due, right
away.

Three stores ship:

* ``MemoryJobStore`` (the default): this process only, lost on restart.
* ``RedisJobStore(url="redis://...")`` (``pip install "rational[redis]"``): shared by every worker,
  kept across restarts.
* ``SQLJobStore(database)`` (``pip install "rational[db]"``, from ``rational.stores`` or
  ``rational.jobs``): the same, on the app's SQL database — Postgres in production, SQLite
  elsewhere — so a deployment with Postgres and no Redis is complete::

      from rational.jobs import Jobs, SQLJobStore

      jobs = Jobs(app, store=SQLJobStore(app.db))

  Its tables (``rational_jobs`` and ``rational_job_keys``) are created on first use and start with
  ``rational_``, so the app's migrations leave them alone. On Postgres, ``claim`` is one
  ``UPDATE ... RETURNING`` with ``FOR UPDATE SKIP LOCKED``, so workers on several servers never
  take the same job; ``release`` deletes the claimed record and queues its retry in the same
  transaction.
