"""The setup of the docs under load: nginx, ``--prod`` with several workers, Redis and PostgreSQL. For Linux.

    python benchmarks/production.py --redis redis://localhost:6379/0 \\
        --postgres postgresql+asyncpg://postgres:postgres@localhost:5432/postgres

It starts ``production_app.py`` behind nginx (with docs/howto/code/nginx.conf), sends visitors through it, and prints
Markdown tables. ``--only visitors restart`` runs some of the parts, ``--hours 3`` sets how long the steady load lasts.
The workflow "Load test" runs it on a machine of GitHub.

The visitors run on the same computer and take their share of it, so a server of its own holds more than this says.
Every visitor clicks once a second. People click far less often, so read "visitors" as clicks a second.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import itertools
import json
import multiprocessing
import os
import platform
import re
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Self

import httpx
from load import Visits, visit, waits

from rational import __version__
from rational.testing import parse

ROOT = Path(__file__).resolve().parent.parent
FRONT = "http://127.0.0.1:8080/"
PORT = 8100


# -- the servers ----------------------------------------------------------------------------------------------


class Server:
    """nginx in front of the app: ``workers`` behind one port, or with ``sticky`` each on a port of its own, where
    nginx sends a visitor to the same one every time (``ip_hash``)."""

    def __init__(
        self, args: argparse.Namespace, folder: Path, *, sticky: bool = False, retry: bool = False, **env: str
    ) -> None:
        self.args, self.folder, self.sticky = args, folder, sticky
        self.per_server = " max_fails=0" if retry else ""  # or nginx leaves out a worker that failed for 10 seconds
        self.env = {
            **os.environ,
            "REDIS_URL": args.redis,
            "DATABASE_URL": args.postgres,
            "RATIONAL_SECRET_KEY": "only-for-the-load-test-" + "k" * 20,
            "PYTHONPATH": str(ROOT / "src"),
            **env,
        }
        self.ports = [PORT + n for n in range(args.workers if sticky else 1)]
        self.apps: dict[int, subprocess.Popen[bytes]] = {}

    def start_app(self, port: int) -> None:
        command = [sys.executable, "-m", "rational", "production_app:app", "--app-dir", str(ROOT / "benchmarks")]
        workers = "1" if self.sticky else str(self.args.workers)
        log = (self.folder / f"app-{port}.log").open("ab")
        self.apps[port] = subprocess.Popen(
            [*command, "--prod", "--port", str(port), "--workers", workers],
            env=self.env,
            stdout=log,
            stderr=log,
        )

    def nginx_conf(self) -> str:
        """The file from the docs, for these ports, inside the least that nginx needs around it."""
        site = (ROOT / "docs" / "howto" / "code" / "nginx.conf").read_text(encoding="utf-8")
        site = site.replace("listen 80;", "listen 127.0.0.1:8080;").replace("http://app:8000", "http://app")
        servers = "".join(f" server 127.0.0.1:{port}{self.per_server};" for port in self.ports)
        way = " ip_hash;" if self.sticky else ""
        return (
            f"pid {self.folder}/nginx.pid;\nerror_log {self.folder}/nginx.log;\nworker_rlimit_nofile 65535;\n"
            "events { worker_connections 20000; }\n"
            f"http {{ access_log off; client_body_temp_path {self.folder}/body; proxy_temp_path {self.folder}/proxy;\n"
            f"upstream app {{{way}{servers} }}\n{site}\n}}\n"
        )

    def __enter__(self) -> Self:
        for port in self.ports:
            self.start_app(port)
        conf = self.folder / "nginx.conf"
        conf.write_text(self.nginx_conf(), encoding="utf-8")
        self.nginx = subprocess.Popen(["nginx", "-c", str(conf), "-g", "daemon off;"])
        for port in self.ports:
            self.wait(f"http://127.0.0.1:{port}/")
        self.wait(FRONT)
        return self

    def wait(self, url: str) -> None:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            with contextlib.suppress(OSError):
                urllib.request.urlopen(f"{url}_rational/ready", timeout=2).close()
                return
            time.sleep(0.05)
        logs = "\n".join(log.read_text(encoding="utf-8")[-3000:] for log in self.folder.glob("*.log"))
        raise SystemExit(f"{url} did not start\n{logs}")

    def stop_app(self, port: int) -> None:
        app = self.apps.pop(port)
        app.send_signal(signal.SIGTERM)
        app.wait(60)

    def __exit__(self, *error: object) -> None:
        self.nginx.terminate()
        self.nginx.wait(20)
        for port in list(self.apps):
            self.stop_app(port)
        for log in sorted(self.folder.glob("app-*.log")):
            _, found, trouble = log.read_text(encoding="utf-8").partition("Traceback")
            if found:  # the first error, to look into
                print(f"\n{log.name}: Traceback{trouble[:4000]}", file=sys.stderr, flush=True)
            log.unlink()

    def processes(self) -> dict[int, float]:
        """The app's processes, and the processor time that each has used, in seconds."""
        parents, used = {}, {}
        for stat in Path("/proc").glob("[0-9]*/stat"):
            with contextlib.suppress(OSError):
                fields = stat.read_text().rpartition(")")[2].split()
                parents[int(stat.parent.name)] = int(fields[1])
                used[int(stat.parent.name)] = (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
        family = {app.pid for app in self.apps.values()}
        while more := {pid for pid, parent in parents.items() if parent in family} - family:
            family |= more
        return {pid: used[pid] for pid in family if pid in used}

    def memory(self) -> float:
        """The megabytes that the app's processes hold, what they share counted once."""
        total = 0
        for pid in self.processes():
            with contextlib.suppress(OSError):
                found = re.search(r"^Pss:\s+(\d+)", Path(f"/proc/{pid}/smaps_rollup").read_text(), re.MULTILINE)
                total += int(found[1]) if found else 0
        return total / 1024


def computer() -> tuple[float, float]:
    """The processor time that the whole computer has used, and what it could have used, in ticks."""
    user, nice, system, idle, waiting, *rest = map(int, Path("/proc/stat").read_text().split("\n")[0].split()[1:9])
    return user + nice + system + sum(rest), user + nice + system + sum(rest) + idle + waiting


class Busy:
    """How busy the processors are from here on: one worker's, on average, and the whole computer's."""

    def __init__(self, server: Server) -> None:
        self.server, self.start = server, time.perf_counter()
        self.app, self.all = sum(server.processes().values()), computer()

    def __str__(self) -> str:
        app = (sum(self.server.processes().values()) - self.app) / (time.perf_counter() - self.start)
        used, could = computer()
        return f"{app / self.server.args.workers:.0%} / {(used - self.all[0]) / (could - self.all[1]):.0%}"


# -- the visitors ---------------------------------------------------------------------------------------------


def address(number: int) -> str:
    """The address that a visitor comes from. ``ip_hash`` tells them apart by the first three numbers."""
    return f"127.0.{number % 250}.{1 + number // 250 % 250}"


def group(url: str, click: str | None, think: float, seconds: float, numbers: list[int], everyone: int) -> Visits:
    """The visitors that one process plays."""

    async def play() -> Visits:
        seen, start = Visits(), time.perf_counter()

        async def one(number: int) -> None:
            await asyncio.sleep(seconds / 5 * (number % everyone) / everyone)  # they arrive one by one
            await visit(url, click, think, start + seconds, seen, address(number))

        await asyncio.gather(*(one(number) for number in numbers))
        return seen

    return asyncio.run(play())


class Crowd:
    """Visitors, spread over some processes: one could not keep up with several workers."""

    def __init__(self, processes: int) -> None:
        self.processes = processes
        self.pool = ProcessPoolExecutor(processes, mp_context=multiprocessing.get_context("spawn"))

    async def visit(self, url: str, visitors: int, seconds: float, click: str | None = "Buy") -> Visits:
        loop, seen = asyncio.get_running_loop(), Visits()
        numbers = [list(range(n, visitors, self.processes)) for n in range(self.processes)]
        jobs = [loop.run_in_executor(self.pool, group, url, click, 1.0, seconds, own, visitors) for own in numbers]
        for part in await asyncio.gather(*jobs):
            seen.add(part)
        return seen


def errors(seen: Counter[str]) -> str:
    return ", ".join(f"{n} x {what}" for what, n in seen.most_common()) or "none"


# -- the parts ------------------------------------------------------------------------------------------------


async def visitors(args: argparse.Namespace, folder: Path, crowd: Crowd) -> None:
    """How long people wait as more of them come."""
    for sticky in (False, True):
        way = "each visitor keeps to one worker (`ip_hash`)" if sticky else "any worker answers"
        print(f"\n### More and more visitors: {way}\n")
        print(
            "| Visitors | Clicks/s | Click, ms (p50 / p95 / p99) | Page, ms (p50 / p95 / p99) | Errors | Memory "
            "| Processor: a worker / all |"
        )
        print("|---:|---:|---:|---:|---|---:|---:|", flush=True)
        with Server(args, folder, sticky=sticky, PAGE_TTL="30") as server:
            for number in args.visitors:
                playing = asyncio.create_task(crowd.visit(FRONT, number, args.seconds))
                await asyncio.sleep(args.seconds * 0.3)  # they arrive during the first fifth
                busy = Busy(server)
                await asyncio.sleep(args.seconds * 0.6)
                used, held = str(busy), await asyncio.to_thread(server.memory)
                seen = await playing
                print(
                    f"| {number} | {len(seen.events) / args.seconds:.0f} | {waits(seen.events)} | {waits(seen.pages)} "
                    f"| {errors(seen.errors)} | {held:.0f} MB | {used} |",
                    flush=True,
                )


async def streams(args: argparse.Namespace, folder: Path, crowd: Crowd) -> None:
    """Pages that only watch: the server sends each an update every second."""
    for way, socket in (("server-sent events", ""), ("WebSockets", "1")):
        print(f"\n### Open pages that the server updates every second: {way}\n")
        await open_pages(args, folder, crowd, socket)


async def open_pages(args: argparse.Namespace, folder: Path, crowd: Crowd, socket: str) -> None:
    """Sticky, as the docs say for pages with background tasks: another worker would run the task a second time, and
    refuse the WebSocket."""
    print("| Open pages | Updates/s received | Of those due | Errors | Memory, all | For each page |")
    print("|---:|---:|---:|---|---:|---:|", flush=True)
    with Server(args, folder, sticky=True, PAGE_TTL="30", WEBSOCKET=socket) as server:
        for number in args.streams:
            before = server.memory()
            playing = asyncio.create_task(crowd.visit(FRONT + "live", number, args.seconds, None))
            await asyncio.sleep(args.seconds * 0.9)
            held = await asyncio.to_thread(server.memory)
            seen = await playing
            due = number * args.seconds * 0.9  # they arrive during the first fifth
            print(
                f"| {number} | {seen.updates / args.seconds:.0f} | {min(1, seen.updates / due):.0%} "
                f"| {errors(seen.errors)} | {held:.0f} MB | {(held - before) * 1024 / number:.0f} KB |",
                flush=True,
            )
            await asyncio.sleep(75)  # the server lets go of idle pages once a minute
        print(f"\nAfter everyone left: {server.memory():.0f} MB.", flush=True)


async def open_page(client: httpx.AsyncClient, url: str) -> tuple[dict[str, object], dict[str, str]]:
    """The page's manifest, and the handler of each button by its text."""
    dom = parse((await client.get(url)).text)
    manifest = json.loads(next(iter(dom.find_all("script", id="rw-manifest"))).text)
    return manifest, {b.text.strip(): b.get("data-rw-on-click") for b in dom.find_all("button")}


async def press(client: httpx.AsyncClient, base: str, manifest: dict[str, object], handler: str) -> httpx.Response:
    event = {key: manifest[key] for key in ("v", "page", "rev")} | {"handler": handler, "payload": {}}
    answer = await client.post(
        base + str(manifest["endpoint"]), json=event, headers={"X-RW-CSRF": str(manifest["csrf"])}
    )
    if answer.status_code == 200:
        manifest.update({key: value for key, value in answer.json().items() if key in ("rev", "csrf")})
    return answer


async def buses(args: argparse.Namespace, folder: Path, crowd: Crowd) -> None:
    """Two tabs of one visitor on two workers: how long until a click in one shows in the other."""
    print("\n### A click in one tab, shown in another that a different worker holds\n")
    print("| Bus | Visitors with two tabs | Clicks/s | Until it shows, ms (p50 / p95 / p99) | Not shown |")
    print("|---|---:|---:|---:|---:|", flush=True)
    for bus in ("redis", "postgres"):
        with Server(args, folder, sticky=True, BUS=bus) as server:
            one, two = (f"http://127.0.0.1:{port}" for port in server.ports[:2])
            shown: list[float] = []
            lost = 0

            async def pair(number: int, one: str = one, two: str = two, shown: list[float] = shown) -> None:
                nonlocal lost
                await asyncio.sleep(number / 50)
                async with httpx.AsyncClient(timeout=30) as client:
                    first, buttons = await open_page(client, f"{one}/cart")
                    second, _ = await open_page(client, f"{two}/cart")
                    pushed: asyncio.Queue[float] = asyncio.Queue()

                    async def listen() -> None:
                        async with client.stream(
                            "GET", two + str(second["stream"]), params={"page": second["page"]}
                        ) as s:
                            async for line in s.aiter_lines():
                                if line.startswith("data:") and "patches" in line:
                                    pushed.put_nowait(time.perf_counter())

                    listening = asyncio.create_task(listen())
                    await asyncio.sleep(1)
                    for _ in range(int(args.seconds)):
                        while not pushed.empty():
                            pushed.get_nowait()
                        started = time.perf_counter()
                        await press(client, one, first, buttons["Add"])
                        try:
                            shown.append(await asyncio.wait_for(pushed.get(), 5) - started)
                        except TimeoutError:
                            lost += 1
                        await asyncio.sleep(1)
                    listening.cancel()

            started = time.perf_counter()
            await asyncio.gather(*(pair(number) for number in range(args.pairs)))
            took = time.perf_counter() - started
            rate = (len(shown) + lost) / took
            print(f"| {bus} | {args.pairs} | {rate:.0f} | {waits(shown)} | {lost} |", flush=True)


async def restart(args: argparse.Namespace, folder: Path, crowd: Crowd) -> None:
    """A deploy while people use the site."""
    print(f"\n### A restart while {args.steady} visitors click\n")
    print("| How | Longest time without an answer | Clicks answered | Errors that visitors met |")
    print("|---|---:|---:|---|", flush=True)
    ways = {
        "all workers at once": (False, False),
        "one after the other, nginx as it is": (True, False),
        "one after the other, `max_fails=0`": (True, True),
    }
    for how, (sticky, retry) in ways.items():
        with Server(args, folder, sticky=sticky, retry=retry) as server:
            playing = asyncio.create_task(crowd.visit(FRONT, args.steady, 40))
            answered = [time.perf_counter()]
            stop = asyncio.Event()

            async def look(answered: list[float] = answered, stop: asyncio.Event = stop) -> None:
                async with httpx.AsyncClient(timeout=30) as client:
                    while not stop.is_set():
                        with contextlib.suppress(httpx.HTTPError):
                            if (await client.get(FRONT)).status_code == 200:
                                answered.append(time.perf_counter())
                        await asyncio.sleep(0.05)

            looking = asyncio.create_task(look())
            await asyncio.sleep(15)
            for port in server.ports:  # one after the other: with several ports, the others go on answering
                await asyncio.to_thread(server.stop_app, port)
                server.start_app(port)
                await asyncio.to_thread(server.wait, f"http://127.0.0.1:{port}/")
            seen = await playing
            stop.set()
            await looking
            gap = max(b - a for a, b in itertools.pairwise(answered))
            print(f"| {how} | {gap:.1f} s | {len(seen.events)} | {errors(seen.errors)} |", flush=True)


async def limits(args: argparse.Namespace, folder: Path, crowd: Crowd) -> None:
    """What is answered when there is too much."""
    print("\n### At the limits\n")
    print("| What | Limit | Answers |")
    print("|---|---|---|", flush=True)
    with Server(args, folder, sticky=True, MAX_PAGES="200"):
        async with httpx.AsyncClient(timeout=30) as client:
            manifest, buttons = await open_page(client, FRONT)
            got: Counter[str] = Counter()
            for number in range(600):
                way = httpx.AsyncHTTPTransport(local_address=address(number + 300))
                async with httpx.AsyncClient(transport=way, timeout=30) as other:
                    got[f"page {(await other.get(FRONT)).status_code}"] += 1
            later = await press(client, FRONT.rstrip("/"), manifest, buttons["Buy"])
        print(f"| 600 visitors open a page and stay | `max_pages=200` | {errors(got)} |")
        print(f"| ...then the first of them clicks | page snapshots are on | click {later.status_code} |", flush=True)
    with Server(args, folder, sticky=True, REAL_LIMITS="1"):
        got = Counter()
        for _ in range(100):
            async with httpx.AsyncClient(timeout=30) as new:
                got[f"page {(await new.get(FRONT)).status_code}"] += 1
        print(f"| 100 new visitors in a moment, from one address | `new_visitor_pages=60/minute` | {errors(got)} |")
        async with httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(local_address="127.0.9.9"), timeout=30
        ) as client:
            manifest, buttons = await open_page(client, FRONT + "cart")
            answers = [await press(client, FRONT.rstrip("/"), manifest, buttons["Add"]) for _ in range(150)]
        got = Counter(f"click {answer.status_code}" for answer in answers)
        print(f"| One visitor clicks 150 times without a pause | `event_burst=40`, `event_rate=20` | {errors(got)} |")


async def steady(args: argparse.Namespace, folder: Path, crowd: Crowd) -> None:
    """The same load for hours, by visitors who come and go."""
    print(f"\n### {args.steady} visitors at a time, for {args.hours:g} hours\n")
    print("| After | Clicks so far | Click, ms (p50 / p95 / p99) | Page, ms (p50 / p95 / p99) | Errors | Memory |")
    print("|---:|---:|---:|---:|---|---:|", flush=True)
    with Server(args, folder, PAGE_TTL="60") as server:
        rounds = max(1, round(args.hours * 3600 / args.stay))
        every = max(1, rounds // 12)
        clicks, lately, start = 0, Visits(), time.perf_counter()
        for number in range(1, rounds + 1):
            lately.add(await crowd.visit(FRONT, args.steady, args.stay))
            if number % every == 0 or number == rounds:
                clicks += len(lately.events)
                minutes = (time.perf_counter() - start) / 60
                print(
                    f"| {minutes:.0f} min | {clicks} | {waits(lately.events)} | {waits(lately.pages)} "
                    f"| {errors(lately.errors)} | {server.memory():.0f} MB |",
                    flush=True,
                )
                lately = Visits()
        await asyncio.sleep(150)
        print(f"\nTwo and a half minutes after the last visitor left: {server.memory():.0f} MB.", flush=True)


PARTS = {part.__name__: part for part in (visitors, streams, buses, restart, limits, steady)}


def hardware() -> str:
    model = re.search(r"model name\s*: (.*)", Path("/proc/cpuinfo").read_text(encoding="utf-8"))
    total = re.search(r"MemTotal:\s+(\d+)", Path("/proc/meminfo").read_text(encoding="utf-8"))
    memory = f"{int(total[1]) / 1024**2:.0f} GB" if total else "?"
    return f"{os.cpu_count()} CPUs ({model[1] if model else platform.machine()}), {memory} of memory"


@contextlib.contextmanager
def crowded(processes: int) -> Iterator[Crowd]:
    crowd = Crowd(processes)
    try:
        yield crowd
    finally:
        crowd.pool.shutdown()


async def main(args: argparse.Namespace) -> None:
    print(
        f"Rational Web {__version__}, Python {platform.python_version()}, {platform.system()}, {hardware()}. nginx, "
        f"{args.workers} workers, Redis and PostgreSQL, and the visitors ({args.processes} processes) on this computer."
    )
    import resource  # not on Windows, where this file can still be imported and checked

    files = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
    resource.setrlimit(resource.RLIMIT_NOFILE, (files, files))  # each open page is a connection
    with crowded(args.processes) as crowd:
        for name in args.only or PARTS:
            with tempfile.TemporaryDirectory() as folder:
                await PARTS[name](args, Path(folder), crowd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--redis", default="redis://localhost:6379/0")
    parser.add_argument("--postgres", default="postgresql+asyncpg://postgres:postgres@localhost:5432/postgres")
    parser.add_argument("--only", nargs="+", choices=PARTS, help="the parts to run (all)")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--processes", type=int, default=2, help="how many processes play the visitors")
    parser.add_argument("--seconds", type=float, default=30, help="how long each row takes")
    parser.add_argument("--visitors", type=int, nargs="+", default=[50, 100, 200, 300, 400])
    parser.add_argument("--streams", type=int, nargs="+", default=[500, 1000, 2000, 2000])
    parser.add_argument("--pairs", type=int, default=50, help="visitors with two tabs")
    parser.add_argument("--steady", type=int, default=100, help="visitors at a time, for the restart and the long run")
    parser.add_argument("--stay", type=float, default=120, help="seconds until a visitor leaves, in the long run")
    parser.add_argument("--hours", type=float, default=0.1, help="how long the long run takes")
    asyncio.run(main(parser.parse_args()))
