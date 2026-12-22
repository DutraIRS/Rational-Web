"""``@cached``: what it keeps, for whom, for how long, and what it refuses to read back."""

import asyncio
import dataclasses
import enum
import json
import logging
import pickle
import time
import types
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import fakeredis
import pytest
from pydantic import BaseModel

from rational import App, Context, cached
from rational import cache as cache_module
from rational.backend import Service, remote
from rational.backend.database import Database
from rational.cache import LRUMemoryStore, invalidate, invalidate_all
from rational.stores import MemorySessionDriver, RedisSessionDriver, SQLSessionDriver
from rational.testing import TestClient

STORES = ["memory", "redis", "sqlite"]


@pytest.fixture(params=STORES)
async def store(request, tmp_path):
    if request.param == "memory":
        yield MemorySessionDriver()
    elif request.param == "redis":
        yield RedisSessionDriver(fakeredis.FakeAsyncRedis())
    else:
        db = Database(f"sqlite+aiosqlite:///{tmp_path / 'cache.db'}")
        yield SQLSessionDriver(db, table=f"cache_{uuid.uuid4().hex[:8]}")
        await db.dispose()


def key_of(fn, *args, **kwargs):
    return fn._rational_cache.storage_key(args, kwargs)


class Product(BaseModel):
    id: int
    name: str
    price: Decimal
    added: datetime


def counted(**options):
    """A cached function and the list of its calls."""
    calls: list[int] = []

    @cached(ttl=60, **options)
    async def product(product_id: int, currency: str = "EUR") -> Product:
        calls.append(product_id)
        await asyncio.sleep(0)
        return Product(
            id=product_id,
            name=f"item {product_id}",
            price=Decimal("9.99"),
            added=datetime(2026, 1, 2, tzinfo=UTC),
        )

    return product, calls


# -- the basics, on every store ----------------------------------------------------------------------------


async def test_a_result_is_computed_once_and_read_back_as_the_annotated_type(store):
    product, calls = counted(store=store)

    first = await product(7)
    second = await product(7)

    assert calls == [7]
    assert (
        first == second == Product(id=7, name="item 7", price=Decimal("9.99"), added=datetime(2026, 1, 2, tzinfo=UTC))
    )
    assert isinstance(second, Product) and second is not first  # a copy each time: nobody can change what others get


async def test_the_stored_form_is_json_never_pickle(store):
    product, _ = counted(store=store)
    await product(1)

    raw = await store.get(await key_of(product, 1))

    assert json.loads(raw)["name"] == "item 1"
    assert not raw.startswith(b"\x80")  # a pickle stream starts with a protocol marker


async def test_different_arguments_are_different_results_and_spelling_does_not_matter(store):
    product, calls = counted(store=store)

    await product(1)
    await product(2)
    await product(product_id=1)  # the same call, spelled differently
    await product(1, "EUR")  # and with the default written out
    await product(1, currency="USD")

    assert calls == [1, 2, 1]


async def test_nothing_is_shared_between_functions_or_with_a_shared_store_prefix(store):
    first, first_calls = counted(store=store)
    second, second_calls = counted(store=store)

    await first(1)
    await second(1)  # the same qualified name from the same factory: the same cache, on purpose (two workers)

    assert first_calls == [1] and second_calls == []

    @cached(ttl=60, store=store)
    async def other(product_id: int) -> int:
        return product_id

    assert await other(1) == 1  # another function: another key, never a Product


async def test_values_that_are_not_models_round_trip(store):
    @cached(ttl=60, store=store)
    async def numbers(n: int) -> list[tuple[int, str]]:
        return [(i, str(i)) for i in range(n)]

    @cached(ttl=60, store=store)
    async def maybe(n: int) -> str | None:
        maybe.calls += 1
        return None

    maybe.calls = 0
    assert await numbers(3) == await numbers(3) == [(0, "0"), (1, "1"), (2, "2")]
    assert await maybe(1) is None and await maybe(1) is None
    assert maybe.calls == 1  # None is a result like any other


async def test_expiry_is_the_stores_own(store):
    @cached(ttl=1, store=store)
    async def tick() -> int:
        tick.calls += 1
        return tick.calls

    tick.calls = 0
    started = time.monotonic()
    first, second = await tick(), await tick()
    assert first == 1
    if time.monotonic() - started < 1:  # on a loaded machine the second call can come after the expiry
        assert second == 1
    await asyncio.sleep(1.2)

    assert await tick() == second + 1  # expired: computed again


async def test_in_memory_results_expire_after_their_ttl(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(cache_module, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
    product, calls = counted()

    await product(1)
    now[0] += 59
    await product(1)
    assert calls == [1]
    now[0] += 2
    await product(1)
    assert calls == [1, 1]


class Color(enum.Enum):
    RED = "red"


@dataclasses.dataclass
class Point:
    x: int
    tags: list[str]


ROUND_TRIPS = [
    (tuple[int, str], (1, "a")),
    (set[int], {1, 2}),
    (dict[int, str], {1: "a"}),
    (datetime, datetime(2026, 1, 1, tzinfo=UTC)),
    (uuid.UUID, uuid.UUID(int=7)),
    (Color, Color.RED),
    (Point, Point(1, ["a"])),
    (list[Product], [Product(id=1, name="a", price=Decimal("1.50"), added=datetime(2026, 1, 1, tzinfo=UTC))]),
    (float, 3),
    (int | None, None),
]


@pytest.mark.parametrize(("annotation", "value"), ROUND_TRIPS, ids=[str(a) for a, _ in ROUND_TRIPS])
async def test_the_usual_return_types_come_back_equal(annotation, value):
    async def fn():
        return value

    fn.__annotations__["return"] = annotation
    wrapped = cached(ttl=60)(fn)

    assert await wrapped() == await wrapped() == value


# -- concurrency and errors ----------------------------------------------------------------------------------


async def test_callers_that_arrive_together_share_one_computation(store):
    started = asyncio.Event()
    release = asyncio.Event()
    calls = []

    @cached(ttl=60, store=store)
    async def slow(n: int) -> int:
        calls.append(n)
        started.set()
        await release.wait()
        return n * 2

    callers = [asyncio.create_task(slow(21)) for _ in range(5)]
    await started.wait()
    await asyncio.sleep(0.01)
    release.set()

    assert await asyncio.gather(*callers) == [42] * 5
    assert calls == [21]
    assert await slow(21) == 42 and calls == [21]


async def test_other_keys_do_not_wait_for_each_other():
    gate = asyncio.Event()

    @cached(ttl=60)
    async def work(n: int) -> int:
        if n == 1:
            await gate.wait()
        return n

    stuck = asyncio.create_task(work(1))
    await asyncio.sleep(0.01)

    assert await asyncio.wait_for(work(2), 1) == 2
    gate.set()
    assert await stuck == 1


async def test_an_exception_is_not_cached_and_every_waiter_gets_it():
    calls = []
    gate = asyncio.Event()

    @cached(ttl=60)
    async def flaky(n: int) -> int:
        calls.append(n)
        await gate.wait()
        if len(calls) == 1:
            raise RuntimeError("boom")
        return n

    waiting = [asyncio.create_task(flaky(1)) for _ in range(3)]
    await asyncio.sleep(0.01)
    gate.set()
    results = await asyncio.gather(*waiting, return_exceptions=True)

    assert all(isinstance(r, RuntimeError) for r in results) and len(calls) == 1
    assert await flaky(1) == 1  # nothing was kept: it runs again
    assert await flaky(1) == 1 and len(calls) == 2


async def test_a_waiter_that_gives_up_does_not_stop_the_others():
    release = asyncio.Event()

    @cached(ttl=60)
    async def slow() -> int:
        await release.wait()
        return 5

    first = asyncio.create_task(slow())
    second = asyncio.create_task(slow())
    await asyncio.sleep(0.01)
    first.cancel()
    release.set()

    assert await second == 5
    with pytest.raises(asyncio.CancelledError):
        await first


async def test_when_every_waiter_gives_up_the_work_stops():
    stopped = []

    @cached(ttl=60)
    async def slow() -> int:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            stopped.append(1)
            raise
        return 1

    waiters = [asyncio.create_task(slow()) for _ in range(2)]
    await asyncio.sleep(0.01)
    for waiter in waiters:
        waiter.cancel()
    await asyncio.gather(*waiters, return_exceptions=True)
    await asyncio.sleep(0.01)

    assert stopped == [1]
    assert not slow._rational_cache.flights


async def test_a_result_computed_while_the_key_was_invalidated_is_not_stored():
    release = asyncio.Event()
    versions = ["old"]

    @cached(ttl=60)
    async def read() -> str:
        value = versions[0]
        await release.wait()
        return value

    running = asyncio.create_task(read())
    await asyncio.sleep(0.01)
    versions[0] = "new"
    await invalidate(read)  # the data changed while the call was reading it
    release.set()

    assert await running == "old"  # the caller that was already waiting gets what it started with
    assert await read() == "new"  # nobody else does


# -- invalidation --------------------------------------------------------------------------------------------


async def test_one_key_can_be_forgotten(store):
    product, calls = counted(store=store)
    await product(1)
    await product(2)

    await invalidate(product, 1)
    await product(1)
    await product(2)

    assert calls == [1, 2, 1]


async def test_every_key_of_a_function_can_be_forgotten(store):
    product, calls = counted(store=store)
    other, other_calls = counted(store=store)
    other.__qualname__ = "somewhere.else"
    for n in (1, 2, 3):
        await product(n)

    await invalidate_all(product)
    for n in (1, 2, 3):
        await product(n)

    assert calls == [1, 2, 3, 1, 2, 3]
    assert other_calls == []


async def test_a_shared_stores_invalidation_reaches_the_other_worker():
    store = MemorySessionDriver()
    first, _ = counted(store=store)
    second, second_calls = counted(store=store)  # the same function in another process
    await first(1)
    await second(1)
    assert second_calls == []

    await invalidate_all(first)
    await second(1)

    assert second_calls == [1]


async def test_invalidating_a_key_that_is_not_stored_is_fine():
    product, calls = counted()
    await invalidate(product, 99)
    await invalidate_all(product)
    await product(99)
    assert calls == [99]


async def test_invalidation_needs_a_cached_function():
    async def plain() -> int:
        return 1

    with pytest.raises(TypeError, match="not decorated"):
        await invalidate(plain)
    with pytest.raises(TypeError, match="not decorated"):
        await invalidate_all(plain)


# -- what a stored value may be -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "planted",
    [
        b'{"id": "not a number", "name": "x", "price": "1", "added": "2026-01-02T00:00:00Z"}',
        b'{"id": 1}',
        b'"just a string"',
        b"[1, 2, 3]",
        b"null",
        b"not json at all",
        b"",
        b"\xff\xfe\x00",
        pickle.dumps({"id": 1}),
        pickle.dumps(types.SimpleNamespace),
    ],
)
async def test_a_value_an_attacker_wrote_that_does_not_fit_the_type_is_refused(store, planted, caplog):
    product, calls = counted(store=store)
    caplog.set_level(logging.WARNING, logger="rational.cache")
    await store.set(await key_of(product, 5), planted, 60)

    result = await product(5)

    assert calls == [5]  # computed, not read
    assert result == Product(id=5, name="item 5", price=Decimal("9.99"), added=datetime(2026, 1, 2, tzinfo=UTC))
    assert any("does not fit" in r.getMessage() for r in caplog.records)
    assert "pickle" not in caplog.text and "not a number" not in caplog.text  # the planted bytes stay out of the log
    await product(5)
    assert calls == [5]  # and the good value replaced it


async def test_text_that_would_only_be_coerced_is_refused_too(store):
    @cached(ttl=60, store=store)
    async def count(n: int) -> int:
        count.calls += 1
        return n

    count.calls = 0
    for planted in (b'"5"', b"5.5", b"true", b'{"x": 1}'):
        await store.set(await key_of(count, 5), planted, 60)
        assert await count(5) == 5
    assert count.calls == 4


async def test_a_pickle_in_the_store_is_never_loaded(store):
    ran = []

    class Evil:
        def __reduce__(self):
            return (ran.append, ("code ran",))

    product, _ = counted(store=store)
    await store.set(await key_of(product, 1), pickle.dumps(Evil()), 60)

    await product(1)

    assert ran == []


async def test_a_function_whose_result_does_not_match_its_annotation_fails_loudly():
    @cached(ttl=60)
    async def wrong(n: int) -> int:
        return "not an int"  # type: ignore[return-value]

    with pytest.raises(TypeError, match="does not describe"):
        await wrong(1)


async def test_a_result_json_cannot_carry_fails_loudly():
    @cached(ttl=60)
    async def raw() -> bytes:
        return b"\xff\xfe"

    with pytest.raises(TypeError, match="JSON"):
        await raw()


# -- keys, and who the result is for ---------------------------------------------------------------------------


async def test_key_replaces_the_key():
    calls = []

    @cached(ttl=60, key=lambda query: query.lower().strip())
    async def search(query: str, page: int = 1) -> list[str]:
        calls.append(query)
        return [query]

    await search("Python", 1)
    await search("  python ", 2)  # the key function says page does not matter
    await search("rust")

    assert calls == ["Python", "rust"]


async def test_vary_adds_to_the_arguments():
    calls = []
    language = ["en"]

    @cached(ttl=60, vary=lambda: language[0])
    async def label(product_id: int) -> str:
        calls.append((product_id, language[0]))
        return f"{product_id} in {language[0]}"

    assert await label(1) == "1 in en"
    language[0] = "de"
    assert await label(1) == "1 in de"  # not the English one
    language[0] = "en"
    assert await label(1) == "1 in en" and len(calls) == 2


async def test_arguments_that_are_not_json_say_what_to_do():
    @cached(ttl=60)
    async def render(context: Context) -> str:
        return "hi"

    with pytest.raises(TypeError, match=r"cache key.*key="):
        await render(Context(None))

    @cached(ttl=60, key=lambda: "same for everyone")
    async def render_with_key(context: Context) -> str:
        return "hi"

    assert await render_with_key(Context(None)) == "hi"


async def test_a_method_must_say_what_its_result_depends_on():
    with pytest.raises(TypeError, match=r"vary=.*key=.*shared=True"):

        class Profile:
            @cached(ttl=60)
            async def load(self, user_id: int) -> int:
                return user_id


async def test_shared_vary_and_key_each_allow_a_method():
    class Reports:
        user = "ada"

        @cached(ttl=60, shared=True)
        async def public(self, n: int) -> int:
            Reports.calls += 1
            return n

        @cached(ttl=60, vary=lambda self: self.user)
        async def mine(self, n: int) -> str:
            Reports.calls += 1
            return f"{self.user}:{n}"

        @cached(ttl=60, key=lambda self, n: (self.user, n))
        async def keyed(self, n: int) -> str:
            Reports.calls += 1
            return f"{self.user}:{n}"

    Reports.calls = 0
    ada, bob = Reports(), Reports()
    bob.user = "bob"

    assert await ada.public(1) == await bob.public(1) == 1 and Reports.calls == 1  # shared on purpose
    assert await ada.mine(1) == "ada:1"
    assert await bob.mine(1) == "bob:1"  # never ada's
    assert await ada.keyed(1) == "ada:1" and await bob.keyed(1) == "bob:1"
    assert await ada.mine(1) == "ada:1"
    assert Reports.calls == 1 + 2 + 2


async def test_a_bound_method_can_be_invalidated_by_name():
    class Reports:
        @cached(ttl=60, shared=True)
        async def total(self, year: int) -> int:
            Reports.calls += 1
            return year

    Reports.calls = 0
    reports = Reports()
    await reports.total(2026)
    await invalidate(reports.total, 2026)
    await reports.total(2026)
    await invalidate(Reports.total, reports, 2026)
    await reports.total(2026)

    assert Reports.calls == 3


def test_key_and_vary_may_only_ask_for_parameters_the_function_takes():
    with pytest.raises(TypeError, match=r"vary= asks for \['user'\]"):

        @cached(ttl=1, vary=lambda user: user)
        async def f(n: int) -> int:
            return n

    with pytest.raises(TypeError, match="plain parameter"):

        @cached(ttl=1, key=lambda *n: n)
        async def g(n: int) -> int:
            return n


def test_the_options_are_checked():
    with pytest.raises(ValueError, match="positive"):
        cached(ttl=0)
    with pytest.raises(TypeError, match="not both"):
        cached(ttl=1, key=lambda: 1, vary=lambda: 1)
    with pytest.raises(TypeError, match="shared=True"):
        cached(ttl=1, shared=True, vary=lambda: 1)
    with pytest.raises(TypeError, match="max_items"):
        cached(ttl=1, store=MemorySessionDriver(), max_items=5)

    with pytest.raises(TypeError, match="async"):

        @cached(ttl=1)
        def sync(n: int) -> int:
            return n

    with pytest.raises(TypeError, match="return annotation"):

        @cached(ttl=1)
        async def unannotated(n: int):
            return n


async def test_a_return_type_that_checks_nothing_is_refused():
    from typing import Any

    @cached(ttl=1)
    async def anything() -> Any:
        return 1

    with pytest.raises(TypeError, match="accepts anything"):
        await anything()


async def test_a_return_type_pydantic_cannot_handle_is_refused():
    class Handle:
        pass

    @cached(ttl=1)
    async def opaque() -> Handle:
        return Handle()

    with pytest.raises(TypeError, match="cannot cache"):
        await opaque()


# -- the store ----------------------------------------------------------------------------------------------------


async def test_the_in_memory_cache_is_bounded_and_forgets_the_least_recently_used():
    product, calls = counted(max_items=2)
    await product(1)
    await product(2)
    await product(1)  # 2 is now the one used longest ago
    await product(3)  # pushes out 2
    await product(1)
    await product(2)

    assert calls == [1, 2, 3, 2]


async def test_a_store_that_is_down_costs_speed_not_answers(caplog):
    class Down(MemorySessionDriver):
        async def get(self, key):
            raise ConnectionError("cache.internal refused")

        async def set(self, key, value, ttl):
            raise ConnectionError("cache.internal refused")

    product, calls = counted(store=Down())
    caplog.set_level(logging.WARNING, logger="rational.cache")

    assert (await product(1)).id == 1
    assert (await product(1)).id == 1

    assert calls == [1, 1]
    assert any("could not be read" in r.getMessage() for r in caplog.records)
    assert any("could not be written" in r.getMessage() for r in caplog.records)


async def test_the_lru_store_is_a_key_value_store():
    lru = LRUMemoryStore(2)
    await lru.set("a", b"1", 60)
    assert await lru.cas("a", b"1", b"2", 60) and not await lru.cas("a", b"1", b"3", 60)
    assert await lru.cas("b", None, b"x", 60)
    await lru.touch("a", 60)
    await lru.set("c", b"3", 60)  # full: b was used least recently
    assert await lru.get("b") is None and await lru.get("a") == b"2" and len(lru) == 2
    await lru.delete("a")
    await lru.close()
    with pytest.raises(ValueError, match="at least 1"):
        LRUMemoryStore(0)


@pytest.mark.parametrize("make", [LRUMemoryStore, MemorySessionDriver])
async def test_touch_does_not_bring_back_an_expired_entry(make, monkeypatch):
    from rational import stores as stores_module

    now = [1000.0]
    clock = types.SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr(cache_module, "time", clock)
    monkeypatch.setattr(stores_module, "time", clock)
    store = make()
    await store.set("sid", b"session", 60)
    now[0] += 61  # expired, but nothing has read it since, so it is still held
    await store.touch("sid", 60)
    # The SQL and Redis drivers only touch live keys: a session that timed out stays signed out.
    assert await store.get("sid") is None


async def test_a_long_function_name_still_makes_a_short_key():
    @cached(ttl=60)
    async def f(n: int) -> int:
        return n

    f.__wrapped__.__qualname__ = "x" * 400
    cache = cache_module._Cache(f.__wrapped__, ttl=1, store=None, key=None, vary=None, max_items=1, prefix="p:")

    assert len(await cache.storage_key((1,), {})) < 120


# -- services ---------------------------------------------------------------------------------------------------------


def service_app():
    app = App(api_only=True)

    @app.authenticate
    def header_user(ctx: Context):
        return ctx.request.headers.get("x-user") if ctx.request else None

    calls = []

    @app.service
    class Notes(Service):
        @remote(method="GET")
        @cached(ttl=60, vary=lambda self: self.user)
        async def inbox(self, topic: str, limit: int = 10) -> str:
            calls.append(self.user)
            return f"{self.user}'s {topic}"

        @cached(ttl=60, shared=True)
        @remote(method="GET")
        async def about(self) -> str:
            calls.append("about")
            return "public"

    return app, calls


def test_cached_service_methods_keep_their_routes_and_never_cross_users():
    app, calls = service_app()
    client = TestClient(app).http

    ada = client.get("/api/notes/inbox", params={"topic": "mail"}, headers={"x-user": "ada"})
    bob = client.get("/api/notes/inbox", params={"topic": "mail"}, headers={"x-user": "bob"})
    ada_again = client.get("/api/notes/inbox", params={"topic": "mail"}, headers={"x-user": "ada"})

    assert ada.json() == "ada's mail" and ada_again.json() == "ada's mail"
    assert bob.json() == "bob's mail"  # not ada's
    assert calls == ["ada", "bob"]
    schema = client.get("/api/openapi.json").json()["paths"]["/api/notes/inbox"]["get"]
    assert {p["name"] for p in schema["parameters"]} == {"topic", "limit"}  # the wrapper kept the signature
    assert client.get("/api/notes/about").json() == "public" and client.get("/api/notes/about").json() == "public"
    assert calls.count("about") == 1


async def test_a_cancelled_call_does_not_cancel_the_next_caller():
    @cached(ttl=60)
    async def slow(x: int) -> int:
        try:
            await asyncio.sleep(0.05)
        finally:
            await asyncio.sleep(0.05)  # giving a connection back, say
        return x

    first = asyncio.create_task(slow(1))
    await asyncio.sleep(0.01)
    first.cancel()
    await asyncio.sleep(0.01)  # the work is winding down
    assert await asyncio.create_task(slow(1)) == 1
