"""The Redis client behind the Redis session driver, bus and job store: given, or created from a URL."""

from __future__ import annotations

from typing import Any

INSTALL = 'pip install "rational[redis]"'


def redis_from_url(url: str) -> Any:
    """A ``redis.asyncio`` client whose pool checks each connection before lending it out, and waits for a free one.

    redis-py's usual pool raises an error when all its connections are in use, so a moment with many visitors would fail
    requests and lose page snapshots. This one opens at most 50 (or the URL's ``?max_connections=``), and the next
    command waits its turn.

    A connection the server closed (it restarted) is replaced before use instead of failing the next command. redis-py
    7+ skips that check while its "maintenance notifications" (a Redis Enterprise feature) are on, as they are by
    default ("auto"), so they are turned off here. Raises ImportError without the ``redis`` package.
    """
    from redis.asyncio import BlockingConnectionPool, Redis

    options: dict[str, Any] = {}
    try:
        from redis.maint_notifications import MaintNotificationsConfig
    except ImportError:  # redis-py before 7 always checks
        pass
    else:
        options["maint_notifications_config"] = MaintNotificationsConfig(enabled=False)
    return Redis.from_pool(BlockingConnectionPool.from_url(url, **options))


class RedisBacked:
    """Holds a ``redis.asyncio`` client: one passed in, or one created from ``url``.

    Pass a client created without ``decode_responses``. :meth:`close` closes only a client created here;
    one passed in belongs to whoever created it.
    """

    def __init__(self, client: Any = None, *, url: str | None = None) -> None:
        name = type(self).__name__
        self._owns_client = client is None
        if client is None:
            if url is None:
                raise ValueError(f"{name} needs a redis client or url=")
            try:
                client = redis_from_url(url)
            except ImportError as e:
                raise ImportError(f"{name} needs the redis package: {INSTALL}") from e
        self.client = client

    async def close(self) -> None:
        """Close the client if it was created here. Safe to call more than once."""
        if self._owns_client:
            self._owns_client = False
            await self.client.aclose()

    async def ping(self) -> None:
        """Round-trip to Redis (the health check of the app uses it); raises if it cannot be reached."""
        await self.client.ping()
