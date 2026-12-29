Benchmarks
==========

Run them yourself::

   python benchmarks/run.py            # ~15 s, prints a Markdown report
   python benchmarks/run.py --quick

   python benchmarks/load.py           # many visitors at once, over real HTTP: see below
   python benchmarks/production.py     # the whole setup under load, on Linux: see below

Method
------

Requests go through the full ASGI stack **in-process** (``httpx.ASGITransport``):
routing, rendering, CSS compilation, sessions and JSON — on one CPU core, with no
network and no HTTP server. The baseline is plain FastAPI returning an equivalent,
*pre-built* HTML string, i.e. the floor for "Python serving HTML through FastAPI".
A real deployment adds the server's parsing and socket cost to every row equally.

Results
-------

Rational Web 0.7.0b2, Python 3.14.7, Windows 11, Intel Core (Tiger Lake), single process.

.. list-table::
   :header-rows: 1

   * - Scenario
     - Requests/s
     - p50
     - p95
   * - FastAPI baseline: prebuilt HTML string
     - 2,713
     - 0.35 ms
     - 0.46 ms
   * - Rational: static page
     - 1,589
     - 0.59 ms
     - 0.88 ms
   * - Rational: interactive page (counter)
     - 1,187
     - 0.79 ms
     - 1.08 ms
   * - Rational: 100-row table page
     - 355
     - 2.68 ms
     - 3.86 ms
   * - Rational: event round trip (click → patch)
     - 1,192
     - 0.81 ms
     - 1.03 ms

.. list-table::
   :header-rows: 1

   * - Micro-benchmark
     - Result
   * - Render + serialize a 1,000-row keyed table
     - 18.0 ms
   * - Compile a new ``Style`` (cold)
     - 14.6 µs
   * - Compile a seen ``Style`` (cached)
     - 0.4 µs

.. list-table::
   :header-rows: 1

   * - Size
     - Raw
     - gzip
   * - ``runtime.js`` (interactive pages only)
     - 76.4 KiB
     - 23.2 KiB
   * - ``islands.js`` (pages with client components only)
     - 43.8 KiB
     - 13.4 KiB
   * - Theme CSS (immutable, cached)
     - 8.6 KiB
     - 2.2 KiB
   * - Counter event response
     - 0.1 KiB
     - 0.1 KiB
   * - Dashboard example page
     - 12.7 KiB
     - 3.0 KiB

Many visitors at once
---------------------

The numbers above are the framework's cost per request. ``benchmarks/load.py`` answers another question: how long people
wait when many of them use an app at the same time. Each simulated visitor has a session of their own, opens a page over
real HTTP, clicks about once a second and waits for the answer::

   python benchmarks/load.py                                   # its own server: 50, 100, 200 and 400 visitors
   python benchmarks/load.py --live --visitors 1000            # who only watch a page that updates every second
   python benchmarks/load.py --url https://staging.example.com/ --click "Like"      # an app of yours

It prints the 50th, 95th and 99th percentile of the waiting time for pages and for clicks, the errors, and the memory of the
server while the visitors are there and after they left. No results are printed here yet: they depend on the
computer, and on nothing else running on it. Measure on the kind of server that you will use.

To read the report: if the waiting time jumps from one row to the next while the *Measuring* column is well under 100%, the
server's processor is full, and the row before is what one process can hold. More workers hold more
(:doc:`howto/workers`), and :doc:`running` says how many to start.

The whole setup under load
--------------------------

``benchmarks/production.py`` starts what the docs tell you to run: nginx with :doc:`the file from the docs <howto/proxy>`,
two workers in ``--prod``, sessions, page snapshots and rate limits in Redis, and PostgreSQL (:doc:`howto/workers`). Its app is a
shop. A click on "Buy" saves a row in PostgreSQL, writes the session and the page's snapshot to Redis, and draws the 40
products again. Each visitor has a session and an address of their own, clicks once a second, and keeps the page's live
connection open, as a browser does.

The workflow *Load test* runs it on machines of GitHub: 4 virtual CPUs and 16 GB of memory, Python 3.13. **Everything shares
those 4 CPUs**, the databases and the simulated visitors too, so two workers on a computer of their own do better than this.
The numbers are from Rational Web 0.7.0b2.

More and more visitors
~~~~~~~~~~~~~~~~~~~~~~

.. list-table:: Each visitor keeps to one worker (``ip_hash``). Intel Xeon 6975P-C
   :header-rows: 1

   * - Visitors
     - Clicks/s
     - Click: p50 / p95 / p99
     - Page: p50 / p95 / p99
     - Errors
     - Memory, both workers
     - Processor, each worker
   * - 50
     - 46
     - 9 / 18 / 32 ms
     - 10 / 12 / 15 ms
     - none
     - 162 MB
     - 16%
   * - 100
     - 91
     - 9 / 23 / 33 ms
     - 9 / 16 / 20 ms
     - none
     - 183 MB
     - 31%
   * - 200
     - 178
     - 15 / 61 / 165 ms
     - 9 / 23 / 74 ms
     - none
     - 220 MB
     - 64%
   * - 300
     - 219
     - 225 / 654 / 955 ms
     - 12 / 294 / 382 ms
     - none
     - 277 MB
     - 89%
   * - 400
     - 206
     - 755 / 1537 / 1998 ms
     - 81 / 601 / 1088 ms
     - none
     - 326 MB
     - 88%

Two workers are full at about 200 clicks a second. Past that people wait longer, but nobody gets an error. When any worker
answers any click, they are full at about 150, and hold 507 MB instead of 326 with 400 visitors: a worker that has an old copy of the
page draws it from the snapshot first.

Half of a worker's time went into drawing the products again. A page that puts them in components of their own would draw
one of them, not 40.

Open pages that the server updates
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. list-table:: Each page gets a change from the server every second, and nobody clicks. AMD EPYC 7763
   :header-rows: 1

   * - Connection
     - Open pages
     - Updates/s received
     - Of those due
     - Memory, both workers
   * - Server-sent events
     - 500
     - 472
     - 100%
     - 180 MB
   * - Server-sent events
     - 1000
     - 943
     - 100%
     - 223 MB
   * - Server-sent events
     - 2000
     - 1750
     - 97%
     - 284 MB
   * - WebSockets
     - 500
     - 474
     - 100%
     - 202 MB
   * - WebSockets
     - 1000
     - 948
     - 100%
     - 283 MB
   * - WebSockets
     - 2000
     - 1761
     - 98%
     - 382 MB

There were no errors. An open page costs 60 to 90 KB with server-sent events and 100 to 170 KB with a WebSocket, so
memory is not what ends first: at 2500 pages the processors are full, and a page gets about two updates in three
seconds instead of three, still without an error. When everybody has left, the workers keep the memory for the next
visitors: a second round with 2000 pages needed 7 to 11 MB more, not twice as much.

Tabs on different workers
~~~~~~~~~~~~~~~~~~~~~~~~~

50 visitors have two tabs open, on two workers, and click in one of them: 45 clicks a second in all. The other tab shows
it 33 ms later (p99: 35 ms), with the Redis bus and with the PostgreSQL bus. 30 of those are the pause in which the
framework collects changes, so that several become one update. All 1,500 clicks arrived. (Intel Xeon 6973P-C)

A restart
~~~~~~~~~

.. list-table:: While 100 visitors click once a second. AMD EPYC 9V74
   :header-rows: 1

   * - How
     - Longest time without an answer
     - Pages refused
     - Clicks refused
   * - All workers at once (``--workers 2``)
     - 1.6 s
     - 157
     - 100
   * - One after the other, with nginx's defaults
     - 10.2 s
     - 996
     - 100
   * - One after the other, with ``max_fails=0``
     - 0.3 s
     - none
     - none

:ref:`restart-without-a-gap` says how to do the last one.

At the limits
~~~~~~~~~~~~~

* 600 visitors open a page on two workers with ``Limits(max_pages=200)``. All get it, and the page views used least go. The first
  visitor, whose page view is long gone, clicks: the page comes back from its snapshot, and the click counts.
* 100 new visitors come from one address in a moment. 60 get the page, 40 a 429 (``new_visitor_pages="60/minute"``).
* One visitor clicks 150 times without a pause. 47 clicks count, 103 get a 429 (``event_burst=40``, ``event_rate=20``).

Reading the numbers
-------------------

* A static page costs about 0.25 ms more than returning a prebuilt string: Rational keeps
  almost 60% of raw FastAPI throughput while rendering components and compiling CSS.
* An interaction costs about a millisecond of server time; network latency dominates.
* Cost grows with the number of elements, ≈6 µs per element including styling. Very
  large pages (thousands of rows) should paginate or virtualize, as in any SSR framework.
* The browser downloads about 75 KiB of JavaScript, once, and only for interactive pages (about 44 KiB more on pages
  with client components). Rational does not compress what it sends: a proxy or a CDN that does makes that 23 and 13
  KiB.

Is it "blazingly fast"? It is Python, so no — not in the sense of Rust or Go servers. It
is designed so that the framework is never the bottleneck of a typical page, and so that
the browser does very little work. Profiling-driven optimizations so far: caching each
``Style``'s identity at construction (cached style lookups went from 20 µs to under 1 µs)
and caching tag/attribute-name validation.
