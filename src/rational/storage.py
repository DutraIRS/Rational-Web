"""Where uploaded files are kept: a :class:`Storage` protocol and the local-disk implementation.

::

    app = App(storage=LocalStorage("uploads"))           # a folder on this server
    app = App(storage=S3Storage("my-bucket", ...))       # S3, MinIO, R2, Backblaze (see :mod:`rational.s3`)

A storage holds bytes under *keys* that the server makes up (:func:`new_key`); a client's file name is kept
only as data next to the file. An upload handler receives an :class:`UploadedFile`: keep its ``key`` (in your
database, say) and ask the storage for a fresh :meth:`~Storage.url` whenever you show the file.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import time
from collections.abc import AsyncIterable, AsyncIterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import anyio.to_thread
from pydantic import BaseModel, ConfigDict

from .filetypes import content_disposition
from .security import InvalidToken

if TYPE_CHECKING:
    from .app import App

KEY = re.compile(r"[0-9a-f]{32}")
FILES_PATH = "/_rational/files"
_RUNS_IN_PAGES = re.compile(r"script|css|wasm", re.IGNORECASE)  # content types
URL_SALT = "rational.storage.url"
WRITE_BUFFER = 1024 * 1024  # bytes gathered before one write to disk
READ_CHUNK = 64 * 1024


class UploadedFile(BaseModel):
    """A file that an upload handler receives, already stored.

    ``name`` is the client's file name, cleaned of directories and control characters; it is data, never a
    path. ``content_type`` is the type that was checked against the file's first bytes. ``key`` names the
    file in the storage. ``url`` downloads it, for an hour (a signed link: ask the storage for a new one
    later).
    """

    model_config = ConfigDict(frozen=True)

    name: str
    content_type: str
    size: int
    key: str
    url: str


def new_key() -> str:
    """A storage key for a new file: 128 random bits, as 32 hexadecimal characters."""
    return secrets.token_hex(16)


def check_key(key: str) -> str:
    """``key`` if it is one that :func:`new_key` could have made.

    Raises:
        ValueError: it is not (so it could be a path, or reach another object).
    """
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise ValueError(f"not a storage key: {key!r}")
    return key


class Storage(Protocol):
    """What :class:`~rational.App` needs of a place to keep uploads.

    Keys are the 32-character strings of :func:`new_key`. Implementations check them again: a key that
    is not one raises ``ValueError``.
    """

    async def put(self, key: str, chunks: AsyncIterable[bytes], *, content_type: str, name: str) -> int:
        """Store the bytes ``chunks`` yields under ``key``; return how many there were.

        If ``chunks`` raises, or storing fails, nothing is left behind.
        """
        ...

    def open(self, key: str) -> AsyncIterator[bytes]:
        """The stored bytes, in chunks. Raises ``FileNotFoundError`` for a key that holds nothing."""
        ...

    async def delete(self, key: str) -> None:
        """Remove the file; not an error if it is gone already."""
        ...

    def url(self, key: str, *, expires: int = 3600) -> str:
        """A link that downloads the file for ``expires`` seconds."""
        ...

    async def close(self) -> None:
        """Release what the storage holds (connections). Called when the app stops."""
        ...


class LocalStorage:
    """Files in a folder on this server, served by the app itself at ``/_rational/files``.

    Each file is stored under its random key, next to a small ``.meta`` file with its name and type. Download
    links are signed with the app's secret key and expire, so a link works only as long as it was meant to.
    The app serves them with ``X-Content-Type-Options: nosniff`` and, except for a short list of image,
    audio and video types, ``Content-Disposition: attachment``.

    ``base_url`` is put in front of links, for an app mounted under a path or that needs absolute links.
    With several workers, point them all at the same folder (a shared volume).
    """

    def __init__(self, directory: str | os.PathLike[str], *, base_url: str = "") -> None:
        self.directory = Path(directory).resolve()
        self.base_url = base_url.rstrip("/")
        self._app: App | None = None

    def bind(self, app: App) -> None:
        """Called by the app: links are signed with its secret key."""
        self._app = app

    # -- writing ---------------------------------------------------------------------------------------

    async def put(self, key: str, chunks: AsyncIterable[bytes], *, content_type: str, name: str) -> int:
        """Write ``chunks`` to a file for ``key`` and return its size. A failed upload leaves no file behind."""
        check_key(key)
        await anyio.to_thread.run_sync(lambda: self.directory.mkdir(parents=True, exist_ok=True))
        partial = self.directory / f"{key}.part"
        size = 0
        try:
            with partial.open("wb") as out:
                buffered: list[bytes] = []
                held = 0
                async for chunk in chunks:
                    size += len(chunk)
                    buffered.append(chunk)
                    held += len(chunk)
                    if held >= WRITE_BUFFER:
                        await anyio.to_thread.run_sync(out.write, b"".join(buffered))
                        buffered, held = [], 0
                await anyio.to_thread.run_sync(out.write, b"".join(buffered))
            meta = {"name": name, "content_type": content_type, "size": size}
            await anyio.to_thread.run_sync(self._finish, key, partial, json.dumps(meta))
        except BaseException:
            with contextlib.suppress(OSError):
                partial.unlink()
            with contextlib.suppress(OSError):
                self._meta_path(key).unlink()
            raise
        return size

    def _finish(self, key: str, partial: Path, meta: str) -> None:
        self._meta_path(key).write_text(meta, "utf-8")
        os.replace(partial, self._path(key))

    async def delete(self, key: str) -> None:
        """Remove the file and its metadata, if they exist."""
        check_key(key)

        def remove() -> None:
            for path in (self._path(key), self._meta_path(key), self.directory / f"{key}.part"):
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()

        await anyio.to_thread.run_sync(remove)

    def remove_stale(self, max_age: float = 3600) -> int:
        """Delete half-written files older than ``max_age`` seconds (a crash leaves them); how many went."""
        removed = 0
        if self.directory.is_dir():
            for path in self.directory.glob("*.part"):
                with contextlib.suppress(OSError):
                    if time.time() - path.stat().st_mtime > max_age:
                        path.unlink()
                        removed += 1
        return removed

    # -- reading ---------------------------------------------------------------------------------------

    def _path(self, key: str) -> Path:
        return self.directory / check_key(key)

    def _meta_path(self, key: str) -> Path:
        return self.directory / f"{check_key(key)}.meta"

    def locate(self, key: str) -> tuple[Path, dict[str, Any]]:
        """The file's path and its metadata (``name``, ``content_type``, ``size``).

        Raises:
            ValueError: ``key`` is not a storage key.
            FileNotFoundError: nothing is stored under it.
        """
        path = self._path(key)
        try:
            meta = json.loads(self._meta_path(key).read_text("utf-8"))
        except (OSError, ValueError):
            raise FileNotFoundError(key) from None
        if not path.is_file() or not isinstance(meta, dict):
            raise FileNotFoundError(key)
        return path, meta

    async def open(self, key: str) -> AsyncIterator[bytes]:
        """Stream the bytes of the file. Raises ``FileNotFoundError`` for a key that holds nothing."""
        path, _ = self.locate(key)
        with path.open("rb") as source:
            while chunk := await anyio.to_thread.run_sync(source.read, READ_CHUNK):
                yield chunk

    # -- links -----------------------------------------------------------------------------------------

    def url(self, key: str, *, expires: int = 3600) -> str:
        """A signed link that downloads the file for ``expires`` seconds.

        Raises ``RuntimeError`` if the storage was not given to an app.
        """
        if self._app is None:
            raise RuntimeError("LocalStorage links need an app: pass the storage to App(storage=...)")
        token = self._app.signer(URL_SALT).sign([check_key(key), int(time.time()) + expires])
        return f"{self.base_url}{FILES_PATH}/{token}"

    def key_for(self, token: str) -> str | None:
        """The key a download link's token names, if it is genuine and has not expired; else ``None``."""
        if self._app is None:
            return None
        try:
            key, expires = self._app.signer(URL_SALT).unsign(token)
            return check_key(key) if time.time() <= float(expires) else None
        except (InvalidToken, ValueError, TypeError):
            return None

    def headers(self, meta: dict[str, Any]) -> dict[str, str]:
        """The headers that make serving a stored file safe: its type, never sniffed, shown only if harmless."""
        content_type = str(meta.get("content_type", "application/octet-stream"))
        # An uploaded script or stylesheet comes from this site, so a page's Content-Security-Policy would let
        # injected HTML run it. As plain bytes no browser does; it is a download either way.
        runs = _RUNS_IN_PAGES.search(content_type) is not None
        return {
            "Content-Type": "application/octet-stream" if runs else content_type,
            "Content-Disposition": content_disposition(str(meta.get("name", "file")), content_type),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
            "Cache-Control": "private, no-cache",
        }

    async def close(self) -> None:
        """Nothing to release."""
