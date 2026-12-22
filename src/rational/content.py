"""Content collections: a folder of Markdown files with front matter, as typed entries to render as pages.

For example::

    from pydantic import BaseModel
    from rational.content import Collection

    class Post(BaseModel):
        title: str
        date: date
        tags: list[str] = []

    posts = Collection("content/blog", schema=Post)

    @app.page("/blog/{slug}", paths=posts.paths)
    class BlogPost(Page):
        slug: str

        def render(self):
            entry = posts.get(self.slug)
            if entry is None:
                raise NotFound("no such post")
            return Column(Heading(entry.meta.title), entry.content())

A file is ``---``, YAML front matter, ``---``, then Markdown (CommonMark, with tables and strikethrough).
Files in subfolders have slugs with a ``/`` (``2026/hello``): route them with ``{slug:path}``. Needs
``pip install "rational[content]"`` (markdown-it-py and PyYAML).
"""

from __future__ import annotations

import itertools
import re
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, TypeVar, overload

from pydantic import BaseModel, ValidationError

from .rendering.nodes import Node, RawHTML

M = TypeVar("M")

FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
SLUG_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class ContentError(ValueError):
    """A content file that cannot be used: bad front matter, or a name that cannot be a URL."""


@dataclass(frozen=True)
class Heading:
    """A heading of an entry, for a table of contents: ``level`` 1 to 6, its text and its ``id`` (the anchor)."""

    level: int
    text: str
    id: str


@dataclass(frozen=True)
class Entry(Generic[M]):
    """One file of a collection: its ``slug`` (the path without ``.md``), front matter and Markdown."""

    slug: str
    meta: M
    body: str
    path: Path
    html: str = field(repr=False)
    headings: tuple[Heading, ...] = ()

    def content(self) -> RawHTML:
        """The Markdown rendered to HTML, ready to put in a component."""
        return RawHTML(self.html)

    def article(self, **attrs: Any) -> Node:
        """The content in an ``<article>``, with ``attrs`` on it (``style=``, ``class_=``...)."""
        from .rendering import h

        return h("article", self.content(), **attrs)


def slugify(text: str) -> str:
    """A heading's text as an anchor: lowercase letters and digits joined by hyphens (accents kept as letters)."""
    text = unicodedata.normalize("NFKC", text).lower()
    words = re.findall(r"\w+", text)
    return "-".join(words) or "section"


def _markdown(allow_html: bool) -> Any:
    try:
        from markdown_it import MarkdownIt
    except ImportError:  # pragma: no cover - depends on the environment
        raise ImportError('content collections need markdown-it-py: pip install "rational[content]"') from None
    return MarkdownIt("commonmark", {"html": allow_html}).enable(["table", "strikethrough"])


def _front_matter(text: str, path: Path) -> tuple[dict[str, Any], str]:
    match = FRONT_MATTER.match(text)
    if match is None:
        return {}, text
    try:
        import yaml
    except ImportError:  # pragma: no cover - depends on the environment
        raise ImportError('front matter needs PyYAML: pip install "rational[content]"') from None
    try:
        data = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise ContentError(f"{path}: the front matter is not valid YAML ({exc})") from None
    if not isinstance(data, dict):
        raise ContentError(f"{path}: the front matter must be a mapping of names to values")
    return data, text[match.end() :]


def _slug(path: Path, root: Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1] == "index":
        parts.pop()  # blog/index.md is "blog", and the collection's own index.md is ""
    for part in parts:
        if not SLUG_PART.match(part):
            raise ContentError(f"{path}: {part!r} cannot be part of a URL; use letters, digits, '.', '_' and '-'")
    return "/".join(parts)


def _render(md: Any, body: str) -> tuple[str, tuple[Heading, ...]]:
    tokens = md.parse(body)
    headings: list[Heading] = []
    used: set[str] = set()
    for i, token in enumerate(tokens):
        if token.type != "heading_open":
            continue
        text = "".join(child.content for child in tokens[i + 1].children or () if child.type in ("text", "code_inline"))
        base = slugify(text)
        numbered = (f"{base}-{n}" for n in itertools.count(1))
        anchor = next(a for a in itertools.chain([base], numbered) if a not in used)
        used.add(anchor)
        token.attrSet("id", anchor)
        headings.append(Heading(int(token.tag[1]), text, anchor))
    return md.renderer.render(tokens, md.options, {}), tuple(headings)


class Collection(Generic[M]):
    """The Markdown files under ``folder`` (and its subfolders), read once and kept in memory.

    ``schema`` is a Pydantic model for the front matter; without one, ``meta`` is the plain mapping. A file
    whose front matter does not fit raises :class:`ContentError` naming the file and the field. An entry with
    ``draft: true`` in its front matter is left out, unless ``drafts=True``. Raw HTML in the Markdown is shown
    as text unless ``allow_html=True``: turn it on only for files you trust, as their HTML goes into the page
    unchanged. Links with ``javascript:`` and similar schemes are never made links.
    """

    @overload
    def __init__(
        self: Collection[dict[str, Any]],
        folder: str | Path,
        schema: None = None,
        *,
        drafts: bool = False,
        allow_html: bool = False,
    ) -> None: ...

    @overload
    def __init__(
        self, folder: str | Path, schema: type[M], *, drafts: bool = False, allow_html: bool = False
    ) -> None: ...

    def __init__(
        self, folder: str | Path, schema: Any = None, *, drafts: bool = False, allow_html: bool = False
    ) -> None:
        self.folder = Path(folder)
        self.schema = schema
        self.drafts = drafts
        self.allow_html = allow_html
        self._entries: dict[str, Entry[M]] | None = None

    def _load(self) -> dict[str, Entry[M]]:
        if self._entries is not None:
            return self._entries
        if not self.folder.is_dir():
            raise ContentError(f"{self.folder} is not a folder")
        md = _markdown(self.allow_html)
        entries: dict[str, Entry[M]] = {}
        for path in sorted(self.folder.rglob("*.md")):
            text = path.read_text(encoding="utf-8-sig")  # some editors put a byte order mark first
            data, body = _front_matter(text, path)
            if data.get("draft") is True and not self.drafts:
                continue
            slug = _slug(path, self.folder)
            if slug in entries:
                raise ContentError(f"{path}: {entries[slug].path} has the same URL, {slug!r}")
            meta = self._meta(data, path)
            html, headings = _render(md, body)
            entries[slug] = Entry(slug, meta, body, path, html, headings)
        self._entries = dict(sorted(entries.items()))  # by slug, whatever the folders' order
        return self._entries

    def _meta(self, data: dict[str, Any], path: Path) -> M:
        if self.schema is None:
            return data  # type: ignore[return-value]
        fields = {k: v for k, v in data.items() if k != "draft"} if issubclass(self.schema, BaseModel) else data
        try:
            return self.schema(**fields)  # type: ignore[no-any-return]
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'front matter'}: {e['msg']}" for e in exc.errors())
            raise ContentError(f"{path}: {problems}") from None

    def reload(self) -> None:
        """Read the files again on next use (after they changed on disk)."""
        self._entries = None

    def get(self, slug: str) -> Entry[M] | None:
        """The entry at ``slug`` (``"2026/hello"`` for ``2026/hello.md``), or ``None``."""
        return self._load().get(slug.strip("/"))

    def all(self, *, key: Callable[[Entry[M]], Any] | None = None, reverse: bool = False) -> list[Entry[M]]:
        """Every entry, by slug, or sorted by ``key``: ``posts.all(key=lambda e: e.meta.date, reverse=True)``."""
        entries = list(self._load().values())
        return sorted(entries, key=key, reverse=reverse) if key is not None else entries

    def paths(self) -> list[dict[str, str]]:
        """``[{"slug": ...}, ...]`` for every entry: give it to ``@app.page(..., paths=posts.paths)`` to export them."""
        return [{"slug": slug} for slug in self._load()]

    def __iter__(self) -> Iterator[Entry[M]]:
        return iter(self.all())

    def __len__(self) -> int:
        return len(self._load())
