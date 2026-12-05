"""Every store an app needs to run on several workers, wired in one place.

Run two workers on one machine with a Redis server on localhost:

    REDIS_URL=redis://localhost:6379/0 RATIONAL_SECRET_KEY=... \
        python -m rational workers:app --prod --workers 2 --app-dir .
"""

import os

from rational import App, Page, PersistentSessionStore, RedisBus, RedisSessionDriver, Text
from rational.bots import Limiter
from rational.jobs import Jobs, RedisJobStore

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

driver = RedisSessionDriver(url=REDIS_URL)  # one connection pool for everything that is a key-value store

app = App(
    # RATIONAL_SECRET_KEY: the same value in every worker, from the environment
    session_store=PersistentSessionStore(driver),  # sessions: logins, CSRF tokens, session data
    page_snapshots=driver,  # any worker can rebuild a page view it does not hold
    bus=RedisBus(url=REDIS_URL),  # live sessions and socket rooms reach every worker
    live_session=True,  # optional: tabs of one browser update each other
)
app.limiter = Limiter(driver)  # @limit and the new-visitor limit count across workers
jobs = Jobs(app, store=RedisJobStore(url=REDIS_URL))  # queued jobs and schedules shared by all workers


@app.page("/")
class Home(Page):
    def render(self):
        return Text("Hello from one of several workers")


if __name__ == "__main__":
    app.run()
