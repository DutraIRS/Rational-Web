"""SQLAlchemy integration: an async engine plus request-scoped sessions.

SQLAlchemy stays the source of truth for ORM semantics; this module only
creates the engine and hands out sessions. Use Alembic for migrations;
``create_all()`` is a development convenience.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

try:
    from sqlalchemy import MetaData, func, inspect, select
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.orm import DeclarativeBase
    from sqlalchemy.pool import NullPool
except ImportError as exc:  # pragma: no cover
    raise ImportError("database support needs SQLAlchemy: pip install 'rational[db]'") from exc


class Model(DeclarativeBase):
    """Optional declarative base. Any SQLAlchemy declarative base works with ``Database``."""


class Database:
    """An async SQLAlchemy engine and session factory for one database URL."""

    def __init__(
        self,
        url: str,
        *,
        echo: bool = False,
        metadata: MetaData | None = None,
        serverless: bool = False,
        **engine_options: Any,
    ) -> None:
        self.url = url
        self.metadata = metadata if metadata is not None else Model.metadata
        if serverless:
            # No pooled connections held between invocations; each use opens and closes its own.
            engine_options.setdefault("poolclass", NullPool)
        if engine_options.get("poolclass") is not NullPool:
            # A pooled connection the server closed (a restart) is replaced before use, not handed out.
            engine_options.setdefault("pool_pre_ping", True)
        self._engine_options = engine_options
        self.engine = create_async_engine(url, echo=echo, **engine_options)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)

    def migration_engine(self) -> AsyncEngine:
        """An engine for one run of migrations: this database's options (TLS, credentials), without a pool."""
        options = {name: v for name, v in self._engine_options.items() if not name.startswith(("pool", "max_overflow"))}
        return create_async_engine(self.url, poolclass=NullPool, **options)

    def session(self) -> AsyncSession:
        """``async with db.session() as session: ...`` — commit explicitly."""
        return self.sessionmaker()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        """A session inside a transaction: commits on success, rolls back on error."""
        async with self.sessionmaker() as session, session.begin():
            yield session

    async def create_all(self, base: type[DeclarativeBase] | None = None) -> None:
        """Create the tables of ``base``'s metadata (the database's own metadata by default) that do not exist."""
        metadata = base.metadata if base is not None else self.metadata
        async with self.engine.begin() as conn:
            await conn.run_sync(metadata.create_all)

    async def upgrade(self, directory: str = "migrations", revision: str = "head") -> None:
        """Apply Alembic migrations (``pip install "rational[migrations]"``); see :mod:`rational.backend.migrations`."""
        import asyncio

        from . import migrations

        await asyncio.to_thread(migrations.upgrade, self, directory, revision)

    async def dispose(self) -> None:
        """Close the engine's connection pool."""
        await self.engine.dispose()


M = TypeVar("M")


@dataclass(frozen=True)
class Paged(Generic[M]):
    """One page of results: ``items``, plus where it sits in the whole."""

    items: list[M]
    total: int
    page: int
    size: int

    @property
    def pages(self) -> int:
        """How many pages the whole result has: at least 1."""
        return max(1, -(-self.total // self.size))


class Repository(Generic[M]):
    """Typed create/read/update/delete for one model, each call in its own transaction::

        notes = Repository(db, Note)
        note = await notes.add(title="Hi", owner_id=user.id)
        mine = await notes.find(Note.owner_id == user.id, order_by=Note.created.desc(), limit=20)
        page = await notes.page(Note.owner_id == user.id, page=2, size=20)

    For anything else, use ``db.transaction()`` and SQLAlchemy directly.
    """

    def __init__(self, db: Database, model: type[M]) -> None:
        self.db = db
        self.model = model

    async def get(self, key: Any) -> M | None:
        """The row with this primary key, or ``None``."""
        async with self.db.session() as session:
            return await session.get(self.model, key)

    async def find(self, *where: Any, order_by: Any = None, limit: int | None = None, offset: int = 0) -> list[M]:
        """The rows matching every ``where`` condition, ordered by ``order_by``, cut by ``limit`` and ``offset``."""
        query = select(self.model).where(*where).offset(offset)
        if order_by is not None:
            query = query.order_by(*order_by) if isinstance(order_by, tuple) else query.order_by(order_by)
        if limit is not None:
            query = query.limit(limit)
        async with self.db.session() as session:
            return list((await session.scalars(query)).all())

    async def count(self, *where: Any) -> int:
        """How many rows match every ``where`` condition."""
        async with self.db.session() as session:
            return int(await session.scalar(select(func.count()).select_from(self.model).where(*where)) or 0)

    async def page(self, *where: Any, page: int = 1, size: int = 20, order_by: Any = None) -> Paged[M]:
        """One page of rows, by primary key unless ``order_by`` says otherwise (without an order,
        a database may repeat or skip rows between pages)."""
        if page < 1 or not 1 <= size <= 1000:
            raise ValueError("page starts at 1 and size is between 1 and 1000")
        if order_by is None:
            mapper: Any = inspect(self.model)
            order_by = mapper.primary_key
        offset = (page - 1) * size
        items = await self.find(*where, order_by=order_by, limit=size, offset=offset)
        last = len(items) < size and (items or page == 1)  # the last page tells how many there are
        return Paged(items, offset + len(items) if last else await self.count(*where), page, size)

    async def add(self, **values: Any) -> M:
        """Insert a row built from ``values`` and return it."""
        async with self.db.transaction() as session:
            row = self.model(**values)
            session.add(row)
        return row

    async def update(self, key: Any, **values: Any) -> M | None:
        """Set columns on the row with this primary key and return it, or ``None`` if there is no such row.

        Raises ``AttributeError`` for a name that is not a column of the model.
        """
        async with self.db.transaction() as session:
            row = await session.get(self.model, key)
            if row is None:
                return None
            for name, value in values.items():
                if not hasattr(self.model, name):
                    raise AttributeError(f"{self.model.__name__} has no column {name!r}")
                setattr(row, name, value)
        return row

    async def delete(self, key: Any) -> bool:
        """Delete the row with this primary key; ``False`` if there was no such row."""
        async with self.db.transaction() as session:
            row = await session.get(self.model, key)
            if row is None:
                return False
            await session.delete(row)
        return True
