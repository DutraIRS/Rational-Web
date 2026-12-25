"""How long visitors wait when many of them use an app at once, over real HTTP.

    python benchmarks/load.py                            # starts a server of its own: 50, 100, 200, 400 visitors
    python benchmarks/load.py --visitors 500 --seconds 60
    python benchmarks/load.py --live                     # visitors who only watch a page that updates every second
    python benchmarks/load.py --url https://staging.example.com/ --click "Like"

Each visitor has a session and a connection of their own. They open the page, click about once every ``--think``
seconds and wait for each answer, as a person would. They arrive during the first fifth of the time.

With ``--url`` the visitors go to an app that already runs. Use it only on a site of yours, and not on the one that
your visitors use. Clicking ``--click`` does what it does for anyone: "Buy" buys. Raise ``pages_per_ip`` and
``new_visitor_pages`` in its ``Limits``: to the server, all of this comes from one address.

What it cannot say: how long the way over the network takes, and what your own database adds. Run it from another
computer if you can, and close what else uses the processor. The last column is how busy the measuring side was: near
100%, it was the one that was slow.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import platform
import random
import ssl
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from rational import App, Button, Column, Heading, Limits, Main, Page, State, Text  # noqa: E402
from rational.testing import parse  # noqa: E402

TLS = ssl.create_default_context()  # shared: making one takes longer than a request
LEFT_AFTER = 5  # seconds until the server forgets a page view that nobody uses


# -- the app under test ---------------------------------------------------------------------------------------


def make_app() -> App:
    many = 1_000_000
    app = App(
        title="Load",
        limits=Limits(
            page_ttl=LEFT_AFTER, max_pages=many, max_new_pages=many, pages_per_ip=None, new_visitor_pages=None
        ),
    )

    @app.page("/")
    class Votes(Page):
        """A list of 30 rows, one of which changes with each click."""

        votes = State(factory=lambda: [0] * 30)

        def vote(self) -> None:
            self.votes = [self.votes[0] + 1, *self.votes[1:]]

        def render(self):
            rows = [Text(f"Row {i}: {n} votes", key=i) for i, n in enumerate(self.votes)]
            return Main(Heading("Votes", level=1), Button("Vote", on_click=self.vote), Column(*rows))

    @app.page("/live")
    class Clock(Page):
        """A page that the server updates every second."""

        ticks = State(0)

        def mount(self) -> None:
            self.run_task(self.tick)

        async def tick(self) -> None:
            while True:
                await asyncio.sleep(1)
                self.ticks += 1

        def render(self):
            return Main(Heading("Clock", level=1), Text(f"{self.ticks} seconds"))

    @app.fastapi.get("/stats")
    def stats() -> dict[str, int]:
        app.pages.sweep()
        return {"pid": os.getpid(), "pages": len(app.pages.values())}

    return app


@contextlib.contextmanager
def own_server() -> Iterator[str]:
    """``make_app()`` in a process of its own, as ``--prod`` would run it."""
    port = 8300 + os.getpid() % 1000
    command = [sys.executable, "-m", "uvicorn", "load:make_app", "--factory", "--app-dir", str(ROOT / "benchmarks")]
    server = subprocess.Popen([*command, "--port", str(port), "--log-level", "warning", "--no-access-log"])
    url = f"http://127.0.0.1:{port}/"
    try:
        for _ in range(150):
            try:
                httpx.get(f"{url}stats")
                break
            except httpx.TransportError:
                if server.poll() is not None:
                    break
                time.sleep(0.1)
        if server.poll() is not None:
            raise SystemExit("the server did not start")
        yield url
    finally:
        server.terminate()
        server.wait(10)


def memory(pid: int) -> float:
    """The megabytes that a process holds."""
    if platform.system() == "Windows":
        listed = subprocess.check_output(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], text=True)
        return int("".join(c for c in listed.rsplit('"', 2)[1] if c.isdigit())) / 1024
    return int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)], text=True)) / 1024


# -- the visitors ---------------------------------------------------------------------------------------------


class Visits:
    """What the visitors of one round saw: seconds waited for pages and events, updates and what went wrong."""

    def __init__(self) -> None:
        self.pages: list[float] = []
        self.events: list[float] = []
        self.updates = 0
        self.errors: Counter[str] = Counter()

    def add(self, other: Visits) -> None:
        """What the visitors of another process saw."""
        self.pages += other.pages
        self.events += other.events
        self.updates += other.updates
        self.errors += other.errors


class Browser(httpx.AsyncClient):
    """A visitor's connections and cookies. ``address``: the one of this computer's addresses that they come from."""

    def __init__(self, address: str | None = None) -> None:
        way = httpx.AsyncHTTPTransport(verify=TLS, local_address=address)
        super().__init__(transport=way, timeout=30, follow_redirects=True)
        self.address = address


async def visit(
    url: str, click: str | None, think: float, until: float, seen: Visits, address: str | None = None
) -> None:
    """One visitor, from their arrival to ``until``. An error is counted, and they open the page again."""
    async with Browser(address) as client:
        while (left := until - time.perf_counter()) > 0:
            try:
                async with asyncio.timeout(left + 30):
                    await use_page(client, url, click, think, until, seen)
            except (httpx.HTTPError, TimeoutError) as error:
                seen.errors[type(error).__name__] += 1
                await asyncio.sleep(think)


async def use_page(client: Browser, url: str, click: str | None, think: float, until: float, seen: Visits) -> None:
    """Open the page, then click on it or watch it. Returns when the time is over or an event was refused."""
    started = time.perf_counter()
    response = await client.get(url)
    if response.status_code != 200:
        seen.errors[f"page {response.status_code}"] += 1
        return await asyncio.sleep(think)
    seen.pages.append(time.perf_counter() - started)
    dom = parse(response.text)
    manifest = json.loads(next(iter(dom.find_all("script", id="rw-manifest"))).text)
    if click is None:
        return await watch(client, url, manifest, until, seen)
    handler = next((b.get("data-rw-on-click") for b in dom.find_all("button") if b.text.strip() == click), None)
    if handler is None:
        raise SystemExit(f"the page has no button {click!r} that sends an event")
    following = asyncio.create_task(follow(client, url, manifest, until, seen)) if manifest["stream"] else None
    try:
        await clicks(client, url, manifest, handler, think, until, seen)
    finally:
        if following:
            following.cancel()
            await asyncio.wait([following])


async def clicks(
    client: Browser,
    url: str,
    manifest: dict[str, Any],
    handler: str,
    think: float,
    until: float,
    seen: Visits,
) -> None:
    """Click until the time is over or an event was refused."""
    while time.perf_counter() < until:
        await asyncio.sleep(random.uniform(0.5, 1.5) * think)
        event = {key: manifest[key] for key in ("v", "page", "rev")} | {"handler": handler, "payload": {}}
        started = time.perf_counter()
        answer = await client.post(
            urljoin(url, manifest["endpoint"]), json=event, headers={"X-RW-CSRF": manifest["csrf"]}
        )
        if answer.status_code != 200:
            seen.errors[f"event {answer.status_code}"] += 1
            return
        seen.events.append(time.perf_counter() - started)
        manifest |= {key: value for key, value in answer.json().items() if key in ("rev", "csrf")}


async def follow(client: Browser, url: str, manifest: dict[str, Any], until: float, seen: Visits) -> None:
    """Keep the page's live connection open while its visitor clicks. As in the browser, a lost one is opened again,
    later each time."""
    wait = 0.5
    while time.perf_counter() < until:
        opened = time.perf_counter()
        with contextlib.suppress(httpx.HTTPError):  # the visitor sees nothing of it: only what they click counts
            await watch(client, url, manifest, until, Visits())
        wait = 1.0 if time.perf_counter() - opened > 5 else min(2 * wait, 30)
        await asyncio.sleep(wait * random.uniform(0.5, 1))


async def watch(client: Browser, url: str, manifest: dict[str, Any], until: float, seen: Visits) -> None:
    """Count the updates that the server pushes to the page, over what the browser would use."""
    if manifest["ws"]:
        return await watch_socket(client, url, manifest, until, seen)
    stream = urljoin(url, manifest["stream"])
    async with client.stream("GET", stream, params={"page": manifest["page"]}, timeout=60) as response:
        if response.status_code != 200:
            seen.errors[f"stream {response.status_code}"] += 1
            return None
        async for line in response.aiter_lines():
            seen.updates += line.startswith("data:")
            if time.perf_counter() >= until:
                return None
    return None


async def watch_socket(client: Browser, url: str, manifest: dict[str, Any], until: float, seen: Visits) -> None:
    from websockets.asyncio.client import connect  # comes with uvicorn[standard]
    from websockets.exceptions import WebSocketException
    from websockets.typing import Origin

    where = urljoin(url, manifest["ws"]).replace("http", "ws", 1) + f"?page={manifest['page']}"
    cookies = "; ".join(f"{cookie.name}={cookie.value}" for cookie in client.cookies.jar)
    origin = Origin(urljoin(url, "/").rstrip("/"))
    try:
        async with (
            asyncio.timeout(until - time.perf_counter() + 5),
            connect(
                where,
                additional_headers={"Cookie": cookies},
                origin=origin,
                proxy=None,
                local_addr=(client.address, 0) if client.address else None,
            ) as socket,
        ):
            async for _ in socket:
                seen.updates += 1
                if time.perf_counter() >= until:
                    return
    except (WebSocketException, OSError) as error:
        seen.errors[type(error).__name__] += 1


def waits(seconds: list[float]) -> str:
    """The 50th, 95th and 99th percentile, in milliseconds."""
    if not seconds:
        return "-"
    ordered = sorted(seconds)
    return " / ".join(f"{ordered[min(len(ordered) - 1, int(len(ordered) * p))] * 1000:.0f}" for p in (0.5, 0.95, 0.99))


async def one_round(url: str, visitors: int, args: argparse.Namespace, pid: int | None) -> str:
    """``visitors`` use the page for ``args.seconds``: one row of the report."""
    before = memory(pid) if pid else 0
    seen = Visits()
    start, busy = time.perf_counter(), time.process_time()
    until = start + args.seconds

    async def arrive(number: int) -> None:
        await asyncio.sleep(args.seconds / 5 * number / visitors)
        await visit(url, None if args.live else args.click, args.think, until, seen)

    everyone = asyncio.gather(*(arrive(number) for number in range(visitors)))
    await asyncio.sleep(args.seconds * 0.9)
    held = f"{memory(pid):.0f} MB (+{(memory(pid) - before) * 1024 / visitors:.0f} KB each)" if pid else "-"
    await everyone
    took = time.perf_counter() - start
    load = (time.process_time() - busy) / took
    errors = ", ".join(f"{n} x {what}" for what, n in seen.errors.most_common()) or "none"
    answered = f"{seen.updates / took:.0f} updates" if args.live else f"{len(seen.events) / took:.0f}"
    return f"| {visitors} | {waits(seen.pages)} | {answered} | {waits(seen.events)} | {errors} | {held} | {load:.0%} |"


def server_stats(url: str) -> dict[str, int]:
    return httpx.get(f"{url}stats").json()


async def main(url: str, args: argparse.Namespace, *, own: bool) -> None:
    target = urljoin(url, "live") if own and args.live else url
    pid = server_stats(url)["pid"] if own else None
    print(
        f"Python {platform.python_version()} on {platform.system()} {platform.release()}, {os.cpu_count()} CPUs; ",
        end="",
    )
    print("the server is one process on the same computer.\n" if own else f"{target}\n")
    print(
        "| Visitors | Page, ms (p50 / p95 / p99) | Events/s | Event, ms (p50 / p95 / p99) "
        "| Errors | Server memory | Measuring |"
    )
    print("|---:|---:|---:|---:|---|---:|---:|", flush=True)
    for visitors in args.visitors:
        print(await one_round(target, visitors, args, pid), flush=True)
        if own:  # wait until the server has let go of this round's page views
            await asyncio.sleep(LEFT_AFTER + 1)
    if pid:
        print(f"\nAfter everyone left: {server_stats(url)['pages']} page views held, {memory(pid):.0f} MB.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--url", help="an app that already runs, instead of one started for this")
    parser.add_argument("--click", default="Vote", help="the text of the button to click")
    parser.add_argument("--live", action="store_true", help="only watch: the page has to update by itself")
    parser.add_argument("--visitors", type=int, nargs="+", default=[50, 100, 200, 400])
    parser.add_argument("--seconds", type=float, default=20, help="how long each round takes")
    parser.add_argument("--think", type=float, default=1.0, help="seconds between a visitor's clicks")
    options = parser.parse_args()
    if options.url:
        asyncio.run(main(options.url, options, own=False))
    else:
        with own_server() as address:
            asyncio.run(main(address, options, own=True))
