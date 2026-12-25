"""``benchmarks/load.py`` against its own app: it has to count what its visitors do, and notice what goes wrong."""

import argparse
import asyncio
import importlib.util
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
import uvicorn

SCRIPT = Path(__file__).resolve().parent.parent / "benchmarks" / "load.py"


@pytest.fixture(scope="module")
def load():
    spec = importlib.util.spec_from_file_location("bench_load", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@asynccontextmanager
async def serving(app):
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="warning"))
    task = asyncio.create_task(server.serve())
    async with asyncio.timeout(10):
        while not server.started:
            await asyncio.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}/"
    finally:
        server.should_exit = True
        await task


async def visits(load, path="", click="Vote"):
    seen = load.Visits()
    async with serving(load.make_app()) as url:
        until = load.time.perf_counter() + 1.5
        await asyncio.gather(*(load.visit(url + path, click, 0.05, until, seen) for _ in range(3)))
    return seen


async def test_visitors_click(load):
    seen = await visits(load)
    assert len(seen.pages) == 3 and len(seen.events) >= 6 and not seen.errors


async def test_visitors_watch(load):
    seen = await visits(load, "live", None)
    assert seen.updates >= 3 and not seen.errors and not seen.events


async def test_errors_are_counted_and_not_timed(load):
    seen = await visits(load, "missing")
    assert seen.errors["page 404"] >= 3 and not seen.pages


async def test_a_round_is_one_row_of_the_report(load):
    args = argparse.Namespace(seconds=1, think=0.05, click="Vote", live=False)
    async with serving(load.make_app()) as url:
        row = await load.one_round(url, 2, args, None)
    visitors, page, events, event, errors, memory, _ = (cell.strip() for cell in row.strip("| ").split("|"))
    assert (visitors, errors, memory) == ("2", "none", "-")
    assert page.count("/") == event.count("/") == 2 and int(events) > 0
