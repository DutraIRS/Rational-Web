Content collections
===================

A blog, a changelog or documentation is often a folder of Markdown files. ``Collection`` reads one, checks
each file's front matter against a model, and gives you typed entries to render in your pages::

   pip install "rational-web[content]"      # markdown-it-py and PyYAML

A file is front matter between ``---`` lines, in YAML, then Markdown:

.. code-block:: markdown

   ---
   title: Hello
   date: 2026-03-05
   tags: [intro]
   ---
   # Hello

   The first *post*.

Declare what the front matter holds, and serve the entries:

.. code-block:: python

   from datetime import date

   from pydantic import BaseModel

   from rational import App, Column, Heading, NotFound, Page, Text
   from rational.content import Collection

   class Post(BaseModel):
       title: str
       date: date
       tags: list[str] = []

   posts = Collection("content/blog", schema=Post)
   app = App()

   @app.page("/blog")
   class Blog(Page):
       def render(self):
           newest = posts.all(key=lambda e: e.meta.date, reverse=True)
           return Column(*[Text(f"{e.meta.date}: {e.meta.title}") for e in newest])

   @app.page("/blog/{slug:path}", paths=posts.paths)
   class BlogPost(Page):
       slug: str

       def render(self):
           entry = posts.get(self.slug)
           if entry is None:
               raise NotFound("no such post")
           return Column(Heading(entry.meta.title), entry.article())

Entries
-------

* ``slug`` is the file's path without ``.md``: ``hello`` for ``hello.md``, ``2026/second`` for
  ``2026/second.md``, and a folder's ``index.md`` is the folder's own slug. Route nested files with
  ``{slug:path}``. A name that cannot be part of a URL (a space, say) is refused.
* ``meta`` is the front matter as your model, or as a mapping without ``schema``. A file that does not fit
  raises ``ContentError`` naming the file and the field, when the collection is first read.
* ``content()`` is the rendered HTML, to place in any component; ``article(**attrs)`` wraps it in an
  ``<article>``. ``body`` is the Markdown itself, and ``path`` the file.
* ``headings`` lists each heading's level, text and ``id``, for a table of contents. Every heading gets an
  ``id`` (``getting-started``, ``getting-started-1`` for a second one), so ``#getting-started`` links to it.

``get(slug)``, ``all(key=, reverse=)``, iteration and ``len()`` read the collection; ``paths()`` gives the
slugs in the form ``@app.page(paths=)`` takes, so a static export writes every entry (see :doc:`running`).

Markdown and safety
-------------------

Markdown is CommonMark, with tables and strikethrough. HTML written in a file is shown as text, so a file
cannot put a script or a form in your page; ``Collection(..., allow_html=True)`` lets it through, for files
you trust. Links with ``javascript:`` and similar schemes are never made links.

Files are read once, the first time the collection is used, and kept in memory. ``--dev`` restarts the app
when a Python file changes; after changing content files in a running app, call ``posts.reload()``. A file
with ``draft: true`` in its front matter is left out, unless ``Collection(..., drafts=True)``.
