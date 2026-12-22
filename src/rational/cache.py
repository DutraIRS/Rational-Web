"""``@cached``: keep the result of an ``async`` function or service method for a while.

::

    @cached(ttl=60)                                  # in memory: the 1000 most recently used results
    async def product(product_id: int) -> Product: ...

    @cached(ttl=300, store=RedisSessionDriver(url=...))      # in Redis: shared by every worker
    async def exchange_rate(currency: str) -> float: ...

    await invalidate(product, 7)                     # forget one result
    await invalidate_all(product)                    # forget every result of this function

**A cached result is served to everyone who asks with the same key.** The key is made of the function and its
arguments. If the result also depends on who is asking (the signed-in user, the session, the language) and
that is not in the arguments, the first person's data is served to the next. A method of a ``Service`` is the
usual case, and ``@cached`` refuses to decorate a method until you say what its result depends on: see
``vary=``, ``key=`` and ``shared=``.

Results are stored as JSON, written and read back through Pydantic with the function's return annotation. Never
pickle: a shared store is a trust boundary, and unpickling what someone put there runs their code. A stored
value that does not fit the return type is ignored and the function runs again.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import inspect
import json
import logging
import math
import secrets
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeVar, cast

from pydantic import TypeAdapter, ValidationError
from pydantic_core import to_jsonable_python

from . import markers
from .typehints import annotations_of, own_annotations

if TYPE_CHECKING:
    from .stores import KeyValueStore

log = logging.getLogger("rational.cache")

F = TypeVar("F", bound=Callable[..., Awaitable[Any]])

PREFIX = "rational:cache:"
_METHOD_PARAMETERS = ("self", "cls")
_MAX_FUNCTION_NAME = 100  # the stored key must stay short enough for any store (SQL keys are 255 characters)


class LRUMemoryStore:
    """A :class:`~rational.stores.KeyValueStore` in process memory that keeps at most ``max_items`` entries.

    When it is full, the entry used least recently goes. This is what ``@cached`` uses unless you give it a
    ``store``; pass one yourself to let several functions share a bound.
    """

    def __init__(self, max_items: int = 1000) -> None:
        if max_items < 1:
            raise ValueError("max_items must be at least 1")
        self.max_items = max_items
        self._items: OrderedDict[str, tuple[float, bytes]] = OrderedDict()

    async def get(self, key: str) -> bytes | None:
        """The value for ``key``, or ``None`` if it is absent or expired. A hit counts as use."""
        entry = self._items.get(key)
        if entry is None:
            return None
        if entry[0] < time.monotonic():
            del self._items[key]
            return None
        self._items.move_to_end(key)
        return entry[1]

    async def set(self, key: str, value: bytes, ttl: int) -> None:
        """Keep ``value`` for ``ttl`` seconds, dropping the least recently used entries beyond ``max_items``."""
        self._items[key] = (time.monotonic() + ttl, value)
        self._items.move_to_end(key)
        while len(self._items) > self.max_items:
            self._items.popitem(last=False)

    async def cas(self, key: str, expected: bytes | None, value: bytes, ttl: int) -> bool:
        """Set ``key`` only if it currently holds ``expected`` (``None``: if it is absent or expired)."""
        if await self.get(key) != expected:
            return False
        await self.set(key, value, ttl)
        return True

    async def touch(self, key: str, ttl: int) -> None:
        """Give ``key`` a new expiry ``ttl`` seconds from now, if it exists."""
        entry = self._items.get(key)
        if entry is None:
            return
        if entry[0] < time.monotonic():  # expired, not yet swept: gone, as in the SQL and Redis drivers
            del self._items[key]
            return
        self._items[key] = (time.monotonic() + ttl, entry[1])
        self._items.move_to_end(key)

    async def delete(self, key: str) -> None:
        """Remove ``key`` if it exists."""
        self._items.pop(key, None)

    async def close(self) -> None:
        """Nothing to release: the entries live in this process."""

    def clear(self) -> None:
        """Remove every entry."""
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)


@dataclass(eq=False)
class _Flight:
    """One computation that every concurrent caller of a key waits for."""

    task: asyncio.Task[bytes] | None = None
    waiters: int = 0
    stale: bool = field(default=False)  # invalidated while it ran: do not store what it found


class _Cache:
    """The cache of one decorated function. ``@cached`` hangs it on the function (``markers.CACHE``)."""

    def __init__(
        self,
        fn: Callable[..., Awaitable[Any]],
        *,
        ttl: float,
        store: KeyValueStore | None,
        key: Callable[..., Any] | None,
        vary: Callable[..., Any] | None,
        max_items: int,
        prefix: str,
    ) -> None:
        self.fn = fn
        self.ttl = max(1, math.ceil(ttl))
        self.private = store is None  # a store of its own: invalidate_all can empty it instead of keeping a counter
        self.store: KeyValueStore = LRUMemoryStore(max_items) if store is None else store
        self.signature = inspect.signature(fn)
        self.method = bool(self.signature.parameters) and next(iter(self.signature.parameters)) in _METHOD_PARAMETERS
        name = f"{fn.__module__}.{fn.__qualname__}"
        self.key = _by_name(key, self.signature, "key", name)
        self.vary = _by_name(vary, self.signature, "vary", name)
        shown = name if len(name) <= _MAX_FUNCTION_NAME else hashlib.sha256(name.encode()).hexdigest()[:32]
        self.name = name
        self.base = f"{prefix}{shown}:"
        self.adapter: TypeAdapter[Any] | None = None
        self.flights: dict[str, _Flight] = {}

    # -- keys ---------------------------------------------------------------------------------------------

    def _parts(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        """What the key is made of: what ``key=`` returns, else the arguments (and what ``vary=`` returns)."""
        bound = self.signature.bind(*args, **kwargs)
        bound.apply_defaults()
        everything = dict(bound.arguments)  # every parameter, defaults included, by name
        if self.key is not None:
            return {"key": self.key(everything)}
        arguments = dict(everything)
        if self.method:
            del arguments[next(iter(arguments))]  # self is not part of the key: that is for vary= to say
        parts: dict[str, Any] = {"args": arguments}
        if self.vary is not None:
            parts["vary"] = self.vary(everything)
        return parts

    async def _generation(self) -> str:
        if self.private:
            return "0"
        raw = await self._fetch(f"{self.base}generation")
        return "0" if raw is None else raw.decode("ascii", "replace")

    async def storage_key(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
        parts = self._parts(args, kwargs)
        try:
            text = json.dumps(to_jsonable_python(parts), sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError) as e:
            raise TypeError(
                f"{self.name}: an argument cannot be made into a cache key ({e}). Arguments must be "
                "JSON-compatible (numbers, text, lists, dicts, models); pass key= to choose what identifies the call"
            ) from e
        digest = hashlib.sha256(text.encode()).hexdigest()[:32]
        return f"{self.base}{await self._generation()}:{digest}"

    # -- values -------------------------------------------------------------------------------------------

    def _adapter(self) -> TypeAdapter[Any]:
        if self.adapter is None:
            (annotation,) = annotations_of(self.fn, ["return"], owner=self.name).values()
            if annotation in (Any, object):
                raise TypeError(
                    f"{self.name}: its return type accepts anything, so a stored value could not be checked"
                )
            try:
                self.adapter = TypeAdapter(annotation)
            except Exception as e:  # Pydantic raises several kinds of error for a type it cannot handle
                raise TypeError(
                    f"{self.name}: cannot cache a result of type {annotation!r} ({e}); return a Pydantic model, "
                    "a dataclass or plain types"
                ) from e
        return self.adapter

    def _encode(self, value: Any) -> bytes:
        """``value`` as JSON, checked by reading it back the way a later call will."""
        adapter = self._adapter()
        try:
            raw = adapter.dump_json(value, by_alias=True, warnings=False)
            adapter.validate_json(raw, strict=True)
        except (ValidationError, ValueError, TypeError) as e:
            raise TypeError(
                f"{self.name} returned a value its return annotation does not describe, or that JSON cannot carry ({e})"
            ) from e
        return raw

    def _decode(self, raw: bytes) -> tuple[bool, Any]:
        """``(True, value)`` for stored bytes that fit the return type, ``(False, None)`` for anything else."""
        try:
            return True, self._adapter().validate_json(raw, strict=True)
        except (ValidationError, ValueError):
            log.warning("%s: ignored a cached value that does not fit its return type", self.name)
            return False, None

    async def _fetch(self, key: str) -> bytes | None:
        try:
            return await self.store.get(key)
        except Exception:  # the cache is an optimization: a store that is down costs speed, not answers
            log.warning("%s: the cache store could not be read", self.name, exc_info=True)
            return None

    async def _put(self, key: str, raw: bytes) -> None:
        try:
            await self.store.set(key, raw, self.ttl)
        except Exception:  # as in _fetch
            log.warning("%s: the cache store could not be written", self.name, exc_info=True)

    # -- calls --------------------------------------------------------------------------------------------

    async def call(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        key = await self.storage_key(args, kwargs)
        raw = await self._fetch(key)
        if raw is not None:
            hit, value = self._decode(raw)
            if hit:
                return value
        return self._adapter().validate_json(await self._once(key, args, kwargs), strict=True)

    async def _once(self, key: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> bytes:
        """The stored form of the result, computed by one caller for all who ask for ``key`` meanwhile."""
        flight = self.flights.get(key)
        if flight is None:
            flight = self.flights[key] = _Flight()
            flight.task = asyncio.get_running_loop().create_task(self._compute(key, args, kwargs, flight))
            flight.task.add_done_callback(lambda _: self._landed(key, flight))
        assert flight.task is not None
        flight.waiters += 1
        try:
            return await asyncio.shield(flight.task)
        except asyncio.CancelledError:
            flight.waiters -= 1
            if flight.waiters == 0:
                if self.flights.get(key) is flight:  # it may take a while to stop: whoever asks now starts another
                    del self.flights[key]
                flight.task.cancel()  # nobody waits any more: stop the work
            raise

    def _landed(self, key: str, flight: _Flight) -> None:
        if self.flights.get(key) is flight:
            del self.flights[key]
        task = flight.task
        if task is not None and not task.cancelled():
            task.exception()  # an error nobody waited for is not "never retrieved": the waiters raised it

    async def _compute(self, key: str, args: tuple[Any, ...], kwargs: dict[str, Any], flight: _Flight) -> bytes:
        raw = await self._fetch(key)  # another caller may have stored it while this one was on its way
        if raw is not None and self._decode(raw)[0]:
            return raw
        raw = self._encode(await self.fn(*args, **kwargs))
        if not flight.stale:
            await self._put(key, raw)
        return raw

    # -- forgetting ---------------------------------------------------------------------------------------

    async def invalidate(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
        key = await self.storage_key(args, kwargs)
        flight = self.flights.pop(key, None)
        if flight is not None:
            flight.stale = True  # what it finds is already out of date; callers from now on start a new one
        await self.store.delete(key)

    async def invalidate_all(self) -> None:
        for flight in self.flights.values():
            flight.stale = True
        self.flights.clear()
        if isinstance(self.store, LRUMemoryStore) and self.private:
            self.store.clear()
        else:  # every key carries the generation: a new one leaves the old results unreachable until they expire
            lifetime = max(2 * self.ttl, 24 * 3600)  # past the life of any result stored under the old one
            await self.store.set(f"{self.base}generation", secrets.token_hex(8).encode(), lifetime)


def _by_name(
    chooser: Callable[..., Any] | None, signature: inspect.Signature, option: str, name: str
) -> Callable[[dict[str, Any]], Any] | None:
    """``chooser`` as a function of every argument of the call, by name: it asks for the parameters it needs."""
    if chooser is None:
        return None
    wanted = inspect.signature(chooser).parameters
    kinds = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    unknown = [n for n, p in wanted.items() if n not in signature.parameters or p.kind not in kinds]
    if unknown:
        raise TypeError(
            f"{name}: {option}= asks for {unknown}, which the function does not take. Name only its parameters "
            f"({list(signature.parameters)}), each as a plain parameter"
        )
    return lambda arguments: chooser(**{n: arguments[n] for n in wanted})


def cached(
    ttl: float,
    *,
    store: KeyValueStore | None = None,
    key: Callable[..., Any] | None = None,
    vary: Callable[..., Any] | None = None,
    shared: bool = False,
    max_items: int | None = None,
    prefix: str = PREFIX,
) -> Callable[[F], F]:
    """Keep the result of an ``async`` function or method for ``ttl`` seconds.

    ``store`` is any :class:`~rational.stores.KeyValueStore` (``RedisSessionDriver``,
    ``SQLSessionDriver``, your own), so that every worker shares the results. Without one, the function keeps
    its ``max_items`` (1000) most recently used results in memory. The function needs a return annotation,
    which says how a stored result is read back; the result is stored as JSON and a stored value that does not
    fit is ignored.

    The key is the function and its arguments (as JSON; ``self`` of a method is left out). ``key`` is a function
    that returns what identifies the call instead. ``vary`` returns something to add to the arguments: use it
    for what the result depends on and the arguments do not say, such as ``vary=lambda self: self.user.id``.
    Each asks for the parameters it needs by name (``key=lambda query: query.lower()``) and gets the call's
    value for them, a default included. A method must use one of ``key``, ``vary`` or ``shared=True`` (the result
    is the same for everyone), because its ``self`` holds the user and the session and the result may depend on
    them: results are served to everyone with the same key.

    Callers that ask for a missing key at the same time wait for one computation (per process: with a shared
    store, each worker may compute once). An exception is not cached. A store that cannot be reached never
    fails a call: the problem is logged and the function runs. ``prefix`` starts every key in the store.

    Raises:
        TypeError: the function is not async or lacks a return annotation, a method lacks key, vary and shared.
        ValueError: ``ttl`` is not positive.
    """
    if ttl <= 0:
        raise ValueError("ttl must be a positive number of seconds")
    if key is not None and vary is not None:
        raise TypeError("use key= (the whole key) or vary= (an addition to the arguments), not both")
    if shared and (key is not None or vary is not None):
        raise TypeError("shared=True says the result does not depend on who asks; it cannot come with key= or vary=")
    if store is not None and max_items is not None:
        raise TypeError("max_items bounds the in-memory cache; a store you give has its own limits")

    def decorator(fn: F) -> F:
        if not inspect.iscoroutinefunction(fn):
            raise TypeError(f"@cached decorates async functions; {fn.__qualname__} is not one")
        if "return" not in own_annotations(fn):
            raise TypeError(f"{fn.__qualname__} needs a return annotation: it says how a stored result is read back")
        cache = _Cache(fn, ttl=ttl, store=store, key=key, vary=vary, max_items=max_items or 1000, prefix=prefix)
        if cache.method and key is None and vary is None and not shared:
            raise TypeError(
                f"{fn.__qualname__} is a method, and its result may depend on self (for a Service: the signed-in "
                "user and the session) which is not part of the cache key, so one person's result could be served "
                "to another. Say what it depends on: vary=lambda self, ...: self.user.id adds it to the key, "
                "key= replaces the key, and shared=True says the result is the same for everyone"
            )

        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            return await cache.call(args, kwargs)

        setattr(wrapper, markers.CACHE, cache)
        return cast(F, wrapper)  # the same call signature, as functools.wraps has it

    return decorator


def _cache_of(fn: Callable[..., Any]) -> _Cache:
    cache: _Cache | None = getattr(fn, markers.CACHE, None)
    if cache is None:
        raise TypeError(f"{getattr(fn, '__qualname__', fn)!r} is not decorated with @cached")
    return cache


async def invalidate(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
    """Forget the result of the ``@cached`` function ``fn`` for these arguments.

    Pass the arguments you would call it with. For a method, pass a bound method (``self.product``) or the
    function and its instance (``Service.product, service, 7``). Calls that are running now will not store
    their result, but a call running on another worker may.

    Raises:
        TypeError: ``fn`` is not decorated with ``@cached``.
    """
    if inspect.ismethod(fn):
        args = (fn.__self__, *args)
    await _cache_of(fn).invalidate(args, kwargs)


async def invalidate_all(fn: Callable[..., Any]) -> None:
    """Forget every result of the ``@cached`` function ``fn``, on every worker that shares its store.

    Raises:
        TypeError: ``fn`` is not decorated with ``@cached``.
    """
    await _cache_of(fn).invalidate_all()
