"""One worker of the app that ``test_multiworker.py`` starts several times, all sharing one Redis.

Run it by hand like any app:
``RW_REDIS_URL=redis://localhost:6379/0 python tests/multiworker/app.py --prod --port 8001``.

``RW_REDIS_URL``  the shared Redis: sessions, page snapshots, rate limits and jobs live there.
``RW_BUS``        ``redis`` (the default) or ``postgres``: what carries the messages between workers.
``RW_POSTGRES_URL``  the database, for ``RW_BUS=postgres``.
``RW_JOB_LOG``    a file that each job run appends a line to, so the test can count the runs.
"""

import os

from rational import (
    App,
    Button,
    Column,
    Component,
    Page,
    PersistentSessionStore,
    PostgresBus,
    RedisBus,
    RedisSessionDriver,
    State,
    Text,
)
from rational.bots import Limiter, limit
from rational.jobs import Jobs, RedisJobStore

REDIS_URL = os.environ["RW_REDIS_URL"]
JOB_LOG = os.environ.get("RW_JOB_LOG", "")
TICK_SECONDS = 2


def make_bus():
    if os.environ.get("RW_BUS", "redis") == "postgres":
        return PostgresBus(os.environ["RW_POSTGRES_URL"])
    return RedisBus(url=REDIS_URL)


driver = RedisSessionDriver(url=REDIS_URL)
app = App(
    title="Workers",
    live_session=True,
    session_store=PersistentSessionStore(driver),
    page_snapshots=driver,
    bus=make_bus(),
    secure_cookies=False,  # the test speaks plain HTTP
)
app.limiter = Limiter(driver)
jobs = Jobs(app, store=RedisJobStore(url=REDIS_URL), poll=0.1)


class Cart(Component):
    items = State(0, scope="session")  # written by one worker, read (and pushed) on the others

    def add(self):
        self.items += 1

    def render(self):
        return Column(Text(f"Items: {self.items}"), Button("Add", on_click=self.add))


@app.page("/")
class Shop(Page):
    def render(self):
        return Cart()


@app.page("/limited")
@limit("3/minute", per="session")
class Limited(Page):
    def render(self):
        return Text("ok")


def log(line: str) -> None:
    if JOB_LOG:
        with open(JOB_LOG, "a", encoding="utf-8") as f:
            f.write(f"{line} {os.getpid()}\n")


@jobs.job()
def record(token: str) -> None:
    log(f"job {token}")


@jobs.every(seconds=TICK_SECONDS)
def tick() -> None:
    import time

    log(f"tick {int(time.time() // TICK_SECONDS)}")


@app.fastapi.get("/whoami")
async def whoami() -> dict[str, int]:
    return {"pid": os.getpid()}


@app.fastapi.post("/enqueue/{token}")
async def enqueue(token: str) -> dict[str, str]:
    return {"id": await record.enqueue(token)}


if __name__ == "__main__":
    app.run()
