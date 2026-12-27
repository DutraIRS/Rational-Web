"""The guestbook's table and service. The server, the API and the static pages all use this file."""

import os
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from rational.backend import Database, Service, remote
from rational.bots import limit

Name = Annotated[str, Field(min_length=1, max_length=40)]
Message = Annotated[str, Field(min_length=1, max_length=280)]


class Base(DeclarativeBase):
    pass


class EntryRow(Base):
    __tablename__ = "entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(String(280))


class Entry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: Name
    message: Message


database = Database(
    os.environ.get("DATABASE_URL", "sqlite+aiosqlite:///guestbook.db"),
    metadata=Base.metadata,  # what `rational db revision --autogenerate` compares the database with
    serverless=os.environ.get("SERVERLESS") == "1",  # a function keeps no connections between two calls
)


class Guestbook(Service):
    """Read and sign the guestbook."""

    @remote(method="GET")
    async def entries(self) -> list[Entry]:
        """The newest 50 entries."""
        async with self.db.session() as db:
            rows = await db.scalars(select(EntryRow).order_by(EntryRow.id.desc()).limit(50))
            return [Entry.model_validate(row) for row in rows]

    @remote
    @limit("10/minute")
    async def sign(self, name: Name, message: Message) -> None:
        """Add an entry."""
        async with self.db.transaction() as db:
            db.add(EntryRow(name=name, message=message))
