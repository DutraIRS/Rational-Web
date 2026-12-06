"""``Limits``: how much the server holds, accepts and allows, in one place (``App(limits=Limits(...))``).

Live page views and sessions are kept in process memory, and anyone can ask for a new one. The
defaults keep a flood of anonymous requests from pushing out the visitors who are actually using
the site:

* A visitor seen for the first time (no session cookie, or an expired one) gets a page view and a
  session in a separate, smaller pool. They join the main pool when the browser comes back with
  the cookie (its first event, or its next request), so requests that never send the cookie back
  only ever replace each other.
* One session holds at most ``pages_per_session`` page views (16); past that its own oldest one goes.
* One IP address holds at most ``pages_per_ip`` page views (500); past that the one it used least
  recently goes. Sessions are cheap to open, so without this a handful of addresses could fill the
  main pool with page views of their own and push out everyone else's. An office behind one address
  shares the quota: raise it for an intranet.
* One IP address may open at most ``new_visitor_pages`` interactive page views without a session
  cookie (``"60/minute"``); the rest are answered with 429, without a cookie.
* Both limits per address need the visitor's address. Behind a reverse proxy, run with ``--prod`` and
  list the proxy in ``FORWARDED_ALLOW_IPS`` so that the visitor's address is used, not the proxy's;
  ``None`` turns either limit off (when the proxy limits rates itself, say). An IPv6 ``/64`` network
  counts as one address, since one customer is given at least that many.
* With a persistent session store, the record of a first-time visitor is kept for ``NEW_VISITOR_TTL``
  (one hour) until the browser comes back, not for the whole session TTL. With page snapshots, a page
  nobody has used yet keeps its snapshot for as long, whoever opened it (see :mod:`rational.resume`).
"""

from __future__ import annotations

import functools
import ipaddress
import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .bots import Limit

NEW_VISITOR_TTL = 60 * 60  # seconds a first-time visitor's stored session and snapshot wait for the browser


@dataclass(frozen=True)
class Limits:
    """Sizes, rates and time limits for an :class:`~rational.App`.

    Pages
        ``page_ttl``: seconds an idle page view is kept. ``max_pages``: page views of returning
        visitors held in memory; ``max_new_pages``: page views of first-time visitors.
        ``pages_per_session``: page views one session may hold (its oldest goes first).
        ``pages_per_ip``: page views one IP address may hold (the one it used least recently goes
        first; ``None`` for no limit). ``new_visitor_pages``: interactive page views one IP address
        may open without a session cookie (a rate such as ``"60/minute"``, or ``None`` for no limit).
    Events
        ``event_burst`` events at once, then ``event_rate`` per second, per browser session.
        ``max_event_bytes``: the largest event body. ``handler_timeout``: seconds a handler may run
        (``None``: no limit; ``@timeout`` overrides it per handler).
    Requests
        ``max_request_bytes``: the largest request body (413 past it).
    Uploads
        ``max_upload_bytes``: the largest file one upload may send (413 past it; a ``FileInput`` may ask for
        less). ``upload_rate``: files one IP address may upload (``"30/minute"``, or ``None`` for no limit).
        ``upload_quota``: bytes one IP address may upload per hour (500 MiB, or ``None``). Both are counted
        like ``@limit`` (in memory, or shared by the workers through ``app.limiter``), and refused with
        429 before the file is read.
    """

    page_ttl: float = 30 * 60
    max_pages: int = 5_000
    max_new_pages: int = 1_000
    pages_per_session: int = 16
    pages_per_ip: int | None = 500
    new_visitor_pages: str | None = "60/minute"
    event_burst: int = 40
    event_rate: float = 20.0
    max_event_bytes: int = 64 * 1024
    max_request_bytes: int = 10 * 1024 * 1024
    handler_timeout: float | None = None
    max_upload_bytes: int = 10 * 1024 * 1024
    upload_rate: str | None = "30/minute"
    upload_quota: int | None = 500 * 1024 * 1024

    def __post_init__(self) -> None:
        if self.handler_timeout is not None and self.handler_timeout <= 0:
            raise ValueError("handler_timeout must be a positive number of seconds or None")
        for name in ("max_pages", "max_new_pages", "pages_per_session", "event_burst", "max_upload_bytes"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be at least 1")
        if self.pages_per_ip is not None and self.pages_per_ip < 1:
            raise ValueError("pages_per_ip must be at least 1, or None for no limit")
        if self.upload_quota is not None and self.upload_quota < 1:
            raise ValueError("upload_quota must be at least 1 byte or None")
        self.new_visitor_limit  # noqa: B018 - a malformed rate fails now, not on the first visitor
        self.upload_limit  # noqa: B018 - likewise

    @functools.cached_property
    def new_visitor_limit(self) -> Limit | None:
        """``new_visitor_pages`` as a per-IP :class:`~rational.bots.Limit`."""
        from .bots import parse_rate  # bots imports the component layer, which needs this module

        return None if self.new_visitor_pages is None else parse_rate(self.new_visitor_pages)

    @functools.cached_property
    def upload_limit(self) -> Limit | None:
        """``upload_rate`` as a per-IP :class:`~rational.bots.Limit`."""
        from .bots import parse_rate

        return None if self.upload_rate is None else parse_rate(self.upload_rate)

    @functools.cached_property
    def upload_quota_limit(self) -> Limit | None:
        """``upload_quota`` as a per-IP limit of bytes per hour (a :class:`~rational.bots.Limit`)."""
        from .bots import Limit

        return None if self.upload_quota is None else Limit(self.upload_quota, 3600, "ip")


def client_network(address: str | None) -> str | None:
    """What counts as one client for a limit per address: an IPv4 address, or an IPv6 ``/64`` network.

    An internet provider gives each customer at least a ``/64`` (``2**64`` addresses), so counting
    IPv6 addresses one by one would limit nothing. An IPv4 address written as IPv6
    (``::ffff:203.0.113.9``) is that IPv4 address. Anything that is not an IP address (a Unix socket,
    a test client) is returned as it is.
    """
    if not address:
        return None
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(ip, ipaddress.IPv4Address):
        return str(ip)
    if ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    return str(ipaddress.IPv6Network((int(ip) >> 64 << 64, 64)))


class TokenBucket:
    """A rate limit that allows bursts: up to ``burst`` at once, refilled at ``per_second``.

    It starts full. The burst and rate are given on each :meth:`take`, so a bucket follows changed limits.
    """

    __slots__ = ("stamp", "tokens")

    def __init__(self) -> None:
        self.tokens = math.inf
        self.stamp = time.monotonic()

    def take(self, burst: float, per_second: float) -> bool:
        """Spend one token if there is one: ``False`` means over the limit."""
        now = time.monotonic()
        self.tokens = min(burst, self.tokens + (now - self.stamp) * per_second)
        self.stamp = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True
