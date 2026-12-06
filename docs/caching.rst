Caching
=======

``@cached`` keeps the result of an ``async`` function or service method, so that the next call with the
same arguments does not run it again. It suits what is slow and changes rarely: a database query that
fills a home page, a call to another service, an exchange rate.

.. code-block:: python

   from rational import cached

   @cached(ttl=60)                                    # seconds
   async def product(product_id: int) -> Product:
       return await load_product(product_id)

   await product(7)       # runs load_product
   await product(7)       # served from the cache, for the next minute

The return annotation is required: it says how a stored result is read back (see below). Without a
``store`` the results stay in the memory of the process, at most 1000 of them; the one used longest ago is
dropped first (``max_items=`` changes the number).

The danger: one person's data for another
-----------------------------------------

.. danger::

   **A cached result is served to everyone who asks with the same key.** The key is made of the function
   and its arguments. If the result also depends on *who is asking* (the signed-in user, the session, the
   language, a cookie, the time zone) and that is not one of the arguments, the first person's result is
   served to the second. A bug like this leaks private data, passes every test that uses one user, and
   shows up only in production.

.. code-block:: python

   class Orders(Service):
       @cached(ttl=60)                     # refused: TypeError when the module is imported
       async def mine(self) -> list[Order]:
           return await load_orders(self.user.id)     # ... Ada's orders, served to Bob

``@cached`` makes the safe thing the easy thing. A method (a function whose first parameter is ``self``)
**cannot be cached until you say what its result depends on**, because ``self`` is not part of the key and
holds the user and the session. Pick one:

.. code-block:: python

   class Orders(Service):
       @cached(ttl=60, vary=lambda self: self.user.id)     # the user is added to the key
       async def mine(self) -> list[Order]:
           return await load_orders(self.user.id)

       @cached(ttl=300, shared=True)                       # I checked: the same for everyone
       async def bestsellers(self) -> list[Product]:
           return await load_bestsellers()

``vary=`` adds a value to the key (everything else in the key stays); ``key=`` replaces the key whole
(``key=lambda self, page: (self.user.id, page)``); ``shared=True`` records that you decided the result is the
same for everyone. Each of ``key`` and ``vary`` asks for the parameters it needs by name and gets the call's
value of them, so ``lambda self: self.user.id`` is enough.

Functions that read who is asking from somewhere other than their arguments (a context variable, a global) are
just as dangerous and cannot be detected. Give them the same ``vary=``:

.. code-block:: python

   @cached(ttl=60, vary=lambda: current_language.get())
   async def menu() -> list[MenuItem]: ...

Better still, pass what the result depends on as an argument: ``async def menu(language: str)`` has the
right key without help. An argument that cannot be turned into JSON (a ``Context``, a request) cannot
make a key, and ``@cached`` raises a ``TypeError`` that says so.

Sharing the cache between workers
---------------------------------

Give ``store=`` any :class:`~rational.stores.KeyValueStore` and every worker that uses it sees the same
results: ``RedisSessionDriver`` (``pip install "rational[redis]"``), ``SQLSessionDriver`` (the table is created
on first use) or your own. The same store classes hold sessions, page snapshots and rate limits.

.. code-block:: python

   from functools import partial
   from rational import RedisSessionDriver, cached

   redis = RedisSessionDriver(url="redis://localhost:6379/0")
   app.on_shutdown(redis.close)

   cache = partial(cached, store=redis)

   @cache(ttl=300)
   async def exchange_rate(currency: str) -> float: ...

Keys start with ``rational:cache:`` (``prefix=`` changes it; give each app its own when they share a Redis)
and carry the function's name and a hash of the key. Anyone who can read the store can read the cached results,
so do not put secrets in a cache that others can reach.

What is stored: JSON, never pickle
----------------------------------

A result is written as JSON by Pydantic and read back with the function's return annotation, strictly. A
model, a dataclass, a list of them, ``datetime``, ``Decimal``, ``UUID``, enums, tuples and ``int | None`` all
come back as what they were. Every call gets a fresh copy, so changing a result does not change what the
next caller gets.

Pickle is never used. A shared store is a trust boundary: if the cache could hold pickles, whoever can write to
Redis could make every worker run their code. Here, a value written by someone else that does not fit the return
type (the wrong shape, a string where a number belongs, bytes that are not JSON, a pickle) is **refused**: the
function runs, its result replaces the bad value, and a warning goes to the ``rational.cache`` log without the
bytes in it.

A function whose result does not match its own annotation, or that JSON cannot carry (non-UTF-8 bytes, a
SQLAlchemy object), raises a ``TypeError`` the first time it is called, so that the mistake shows in development.
Annotate with a type that describes the result (not ``Any``).

Calls at the same time, errors and a store that is down
-------------------------------------------------------

Callers that ask for the same missing key at the same time wait for one computation, so a busy page does not
send fifty identical queries when its cache entry expires. With a shared store, that holds per process: each
worker may compute once. If every caller gives up, the work is cancelled.

An exception is never cached: every caller waiting for that computation gets it, and the next call runs the
function again. A store that cannot be reached (Redis restarting) never fails a call: the problem is logged and the
function runs, so a cache outage costs speed, not answers.

Forgetting results
------------------

.. code-block:: python

   from rational.cache import invalidate, invalidate_all

   await invalidate(product, 7)            # the result for these arguments
   await invalidate_all(product)           # every result of this function, on every worker sharing the store

   await invalidate(self.mine)             # a bound method: the arguments you would call it with
   await invalidate(Orders.mine, orders)   # or the function and its instance

Call ``invalidate`` after the data changes. It uses the same key as a call, so a ``key=`` or ``vary=`` that reads
``self.user`` needs the instance (the bound method does that for you). A call that is running when you
invalidate does not store its result, so a stale one does not outlive the change. A call running on *another*
worker may still store one; give results a short ``ttl`` if that matters.

Without a ``store``, ``invalidate_all`` empties the function's cache. With one, it deletes nothing: it gives the
function a new key generation, which the old results are unreachable under and expire from the store by themselves.
Every call then reads the generation from the store first, one extra round trip.

Keys in detail
~~~~~~~~~~~~~~

The key is the function's qualified name plus the arguments as sorted JSON, hashed. ``f(1)``, ``f(product_id=1)`` and
``f(1, "EUR")`` with a default of ``"EUR"`` are one key. A set argument has no fixed order in JSON, so equal sets may
make different keys (a cache miss, never a wrong answer): pass a sorted list instead.
