Data
====

``App(database="postgresql+asyncpg://...")`` gives services ``self.db``. Use SQLAlchemy directly
(``async with self.db.transaction() as s: ...``), or :class:`~rational.backend.database.Repository`
for the everyday operations::

    from rational.backend import Repository

    notes = Repository(self.db, Note)
    note = await notes.add(title="Hi", owner_id=self.user.id)
    page = await notes.page(Note.owner_id == self.user.id, page=2, size=20, order_by=Note.id.desc())
    # page.items, page.total, page.pages; in primary key order unless order_by says otherwise
    await notes.update(note.id, title="Hello")
    await notes.delete(note.id)

Migrations: ``rational db init``, ``rational db revision app.py -m "add notes" --autogenerate``,
``rational db upgrade app.py`` (see :doc:`/services`).
