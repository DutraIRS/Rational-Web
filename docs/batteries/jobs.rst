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
against the function's annotations when the job runs; wrong arguments fail at ``enqueue``.
A plain ``def`` job runs in a worker thread. Delivery is *at least once*: a job cut off by a crash
or a deploy runs again after its lease (5 minutes by default), so a job should be safe to run
twice. A schedule runs at the start of each interval, as with cron: starting the app does not run
it, and a moment when no worker is up is skipped. If the store goes away, workers and schedules
log it and keep trying. In tests, ``await jobs.run_pending()`` runs everything that is due, right
away.
