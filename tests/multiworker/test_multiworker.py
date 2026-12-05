"""Several worker processes sharing one Redis: what has to work across workers, with real servers and sockets.

Each worker is its own process of ``app.py`` on its own port, as behind a load balancer; the test speaks to them
like one browser would (one cookie jar for all). It proves four things:

* a push made by one worker reaches a page held by another (``App(live_session=True)`` over the bus),
* a session written by one worker is read by another,
* the rate limiter counts across workers,
* a job queued through one worker runs once, and a scheduled job runs once per interval, whichever worker is up.

It starts processes and waits for intervals, so it is off unless ``RATIONAL_TEST_WORKERS`` is set (CI does, in
the "workers" job). It uses the Redis at ``RATIONAL_TEST_REDIS`` if set; otherwise ``fakeredis``' TCP server, so
that it also runs on a machine with no Redis. With ``RATIONAL_TEST_POSTGRES`` set it runs a second time with the
PostgreSQL bus carrying the messages instead of Redis::

    RATIONAL_TEST_WORKERS=1 python -m pytest tests/multiworker -q
"""

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("RATIONAL_TEST_WORKERS"), reason="set RATIONAL_TEST_WORKERS=1")

WORKERS = 3
APP = Path(__file__).with_name("app.py")
BUSES = ["redis"] + (["postgres"] if os.environ.get("RATIONAL_TEST_POSTGRES") else [])
FAKE_REDIS = Path(__file__).with_name("fakeredis_server.py")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_port(port, process, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        assert process.poll() is None, "the process stopped before it was listening"
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return
        except OSError:
            time.sleep(0.1)
    raise AssertionError(f"nothing listens on port {port}")


def stop(process):
    process.terminate()
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise AssertionError("a process did not stop when told to") from None


@pytest.fixture(scope="module")
def redis_url():
    if os.environ.get("RATIONAL_TEST_REDIS"):
        yield os.environ["RATIONAL_TEST_REDIS"]
        return
    pytest.importorskip("fakeredis")
    port = free_port()
    process = subprocess.Popen([sys.executable, str(FAKE_REDIS), str(port)])
    try:
        wait_for_port(port, process)
        yield f"redis://127.0.0.1:{port}/0"
    finally:
        process.kill()
        process.wait()


class Cluster:
    def __init__(self, ports, job_log):
        self.ports, self.job_log = ports, job_log

    def url(self, worker, path=""):
        return f"http://127.0.0.1:{self.ports[worker % len(self.ports)]}{path}"

    def job_lines(self):
        return self.job_log.read_text(encoding="utf-8").splitlines() if self.job_log.exists() else []


@pytest.fixture(scope="module", params=BUSES)
def cluster(request, redis_url, tmp_path_factory):
    if request.param == "redis" and sys.platform == "win32" and not os.environ.get("RATIONAL_TEST_REDIS"):
        pytest.skip("fakeredis' TCP server cannot push pub/sub messages on Windows")
    folder = tmp_path_factory.mktemp(f"workers-{request.param}")
    job_log = folder / "jobs.log"
    env = {
        **os.environ,
        "RW_REDIS_URL": redis_url,
        "RW_BUS": request.param,
        "RW_POSTGRES_URL": os.environ.get("RATIONAL_TEST_POSTGRES", ""),
        "RW_JOB_LOG": str(job_log),
        "PYTHONUNBUFFERED": "1",
    }
    ports, processes, logs = [], [], []
    try:
        for n in range(WORKERS):
            port = free_port()
            logs.append(open(folder / f"worker-{n}.log", "wb"))  # noqa: SIM115 - closed below, with the processes
            command = [sys.executable, str(APP), "--prod", "--host", "127.0.0.1", "--port", str(port)]
            processes.append(subprocess.Popen(command, env=env, stdout=logs[-1], stderr=subprocess.STDOUT))
            ports.append(port)
        for port, process in zip(ports, processes, strict=True):
            wait_for_port(port, process, timeout=60)
        yield Cluster(ports, job_log)
    finally:
        failure = None
        for process in processes:
            try:
                stop(process)
            except AssertionError as e:
                failure = e
        for log in logs:
            log.close()
        if failure:
            raise failure


PAGE_ID = re.compile(r'id="rw-manifest">(.*?)</script>', re.DOTALL)


async def open_page(client, url):
    """The page at ``url`` as a browser has it: its manifest, and the id of its button's handler."""
    response = await client.get(url)
    assert response.status_code == 200, response.text
    manifest = json.loads(PAGE_ID.search(response.text).group(1))
    handler = re.search(r'data-rw-on-click="([^"]+)"', response.text).group(1)
    return manifest, handler, response.text


async def click(client, worker_url, manifest, handler):
    payload = {"v": manifest["v"], "page": manifest["page"], "rev": manifest["rev"], "handler": handler}
    response = await client.post(
        worker_url + manifest["endpoint"], json=payload, headers={"x-rw-csrf": manifest["csrf"]}
    )
    assert response.status_code == 200, response.text
    manifest["rev"] = response.json().get("rev", manifest["rev"])


async def frames(response):
    """The ``data:`` frames of an event stream."""
    async for line in response.aiter_lines():
        if line.startswith("data: "):
            yield json.loads(line[6:])


async def test_a_push_from_one_worker_reaches_a_page_held_by_another(cluster):
    async with httpx.AsyncClient(timeout=30) as browser:  # one browser: one cookie jar for every worker
        sender, handler, _ = await open_page(browser, cluster.url(0, "/"))
        watched, _, _ = await open_page(browser, cluster.url(1, "/"))
        stream = browser.stream(
            "GET",
            cluster.url(1, watched["stream"]),
            params={"page": watched["page"]},
            headers={"accept": "text/event-stream"},
            timeout=None,
        )
        async with stream as response:
            seen = frames(response)
            assert await anext(seen) == {"hello": 0}
            arrived = asyncio.Queue()  # a reader task: a timeout must not end the generator it waits on

            async def read():
                async for frame in seen:
                    await arrived.put(frame)

            reader = asyncio.create_task(read())
            try:
                async with asyncio.timeout(30):
                    # The other worker may still be subscribing to the bus when the first click is made: click again.
                    while True:
                        await click(browser, cluster.url(0), sender, handler)
                        try:
                            async with asyncio.timeout(3):
                                while "Items: " not in json.dumps((await arrived.get()).get("patches", [])):
                                    pass
                            return
                        except TimeoutError:
                            continue
            finally:
                reader.cancel()


async def test_a_session_written_by_one_worker_is_read_by_another(cluster):
    async with httpx.AsyncClient(timeout=30) as browser:
        manifest, handler, _ = await open_page(browser, cluster.url(0, "/"))
        await click(browser, cluster.url(0), manifest, handler)
        await click(browser, cluster.url(0), manifest, handler)
        for worker in (1, 2):
            _, _, html = await open_page(browser, cluster.url(worker, "/"))
            assert "Items: 2" in html, f"worker {worker} did not see what worker 0 wrote"


async def test_the_rate_limiter_counts_across_workers(cluster):
    """a limit of 3 a minute is three calls in all, not three per worker."""
    for _ in range(3):  # a try that straddles the start of a new minute proves nothing: make another
        async with httpx.AsyncClient(timeout=30) as browser:
            await open_page(browser, cluster.url(0, "/"))  # the session the limit is counted for
            before = time.time() // 60
            codes = [(await browser.get(cluster.url(worker, "/limited"))).status_code for worker in (0, 1, 2, 0, 1)]
            after = time.time() // 60
        if before == after:
            assert codes == [200, 200, 200, 429, 429]
            return
    raise AssertionError("the rate limit window kept changing under the test")


async def wait_for(check, timeout):
    async with asyncio.timeout(timeout):
        while not check():
            await asyncio.sleep(0.1)


async def test_a_job_runs_once_however_many_workers_look_for_work(cluster):
    tokens = [uuid.uuid4().hex for _ in range(30)]
    async with httpx.AsyncClient(timeout=30) as client:
        for n, token in enumerate(tokens):  # queued through every worker in turn
            response = await client.post(cluster.url(n, f"/enqueue/{token}"))
            assert response.status_code == 200, response.text

    def done():
        return {line.split()[1] for line in cluster.job_lines() if line.startswith("job ")} >= set(tokens)

    await wait_for(done, 30)
    await asyncio.sleep(2)  # a second run, if one is coming, has had time to start
    runs = [line.split()[1] for line in cluster.job_lines() if line.startswith("job ")]
    assert sorted(runs) == sorted(tokens)


async def test_a_scheduled_job_runs_once_per_interval_on_one_worker(cluster):
    def ticks():
        return [line.split()[1] for line in cluster.job_lines() if line.startswith("tick ")]

    await wait_for(lambda: len(set(ticks())) >= 3, 30)
    assert len(ticks()) == len(set(ticks())), f"an interval ran more than once: {ticks()}"
