"""What an uploaded file claims to be, what it looks like, and what it may be called.

A browser tells the server a file's type and name, and both can be lies. Nothing here trusts them:
:func:`check_type` compares the declared type with the file's first bytes (for the common formats),
and :func:`clean_name` turns the name into plain text that is only ever kept as data, never used
as a path.
"""

from __future__ import annotations

import json
import mimetypes
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import quote

from .messages import Message

HEAD_BYTES = 2048  # how much of a file's start is looked at
GENERIC = "application/octet-stream"

# Types that browsers run or render with script. A wildcard such as ``image/*`` does not include them:
# they must be listed by name.
ACTIVE_TYPES = frozenset({"text/html", "application/xhtml+xml", "image/svg+xml"})

# What a browser may show in the page when the file is opened. Everything else downloads. No HTML, no
# SVG (which can carry script), no PDF (viewers run inside the page's origin in some browsers).
INLINE_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "image/avif",
        "text/plain",
        "audio/mpeg",
        "audio/ogg",
        "audio/wav",
        "video/mp4",
        "video/webm",
    }
)

_ZIP_BASED = frozenset(
    {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/vnd.oasis.opendocument.text",
        "application/vnd.oasis.opendocument.spreadsheet",
        "application/vnd.oasis.opendocument.presentation",
        "application/epub+zip",
        "application/java-archive",
        "application/vnd.android.package-archive",
        "application/x-zip-compressed",
    }
)
# What else a file whose bytes show the key may honestly be declared as.
_ALSO = {
    "application/zip": _ZIP_BASED,
    "video/mp4": frozenset({"audio/mp4", "audio/x-m4a", "video/x-m4v", "video/quicktime", "application/mp4"}),
    "application/ogg": frozenset({"audio/ogg", "video/ogg"}),
    "video/webm": frozenset({"audio/webm", "video/x-matroska"}),
    "audio/wav": frozenset({"audio/x-wav", "audio/wave", "audio/vnd.wave"}),
    "audio/mpeg": frozenset({"audio/mp3"}),
    "image/jpeg": frozenset({"image/jpg", "image/pjpeg"}),
    "application/gzip": frozenset({"application/x-gzip"}),
    "image/heic": frozenset({"image/heif"}),
}

# Other names for one type; they are taken for the first.
_ALIASES = {
    "image/jpg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "audio/mp3": "audio/mpeg",
    "application/x-gzip": "application/gzip",
}

_PREFIXES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"%PDF-", "application/pdf"),
    (b"PK\x03\x04", "application/zip"),
    (b"PK\x05\x06", "application/zip"),
    (b"\x1f\x8b", "application/gzip"),
    (b"Rar!\x1a\x07", "application/vnd.rar"),
    (b"7z\xbc\xaf\x27\x1c", "application/x-7z-compressed"),
    (b"ID3", "audio/mpeg"),
    (b"\xff\xfb", "audio/mpeg"),
    (b"\xff\xf3", "audio/mpeg"),
    (b"\xff\xf2", "audio/mpeg"),
    (b"OggS", "application/ogg"),
    (b"fLaC", "audio/flac"),
    (b"\x1a\x45\xdf\xa3", "video/webm"),
)
_HTML_START = re.compile(
    rb"\s*(?:<!doctype\s+html|<(?:html|head|body|script|iframe|h1|div|font|table|a|style|title|b|br|p)[\s/>]|<!--)",
    re.IGNORECASE,
)
_TEXTUAL = re.compile(r"^(?:text/.*|application/(?:json|xml|javascript|x-ndjson)|.*\+(?:json|xml))$")
_SNIFFABLE = (
    {mime for _, mime in _PREFIXES}
    | {"image/webp", "image/avif", "image/heic", "audio/wav", "video/mp4"}
    | {alias for aliases in _ALSO.values() for alias in aliases}
)


class UnsupportedTypeError(ValueError):
    """The file's type is not one the input accepts, or the file is not what it says it is."""


def sniff(head: bytes) -> str | None:
    """The type that the first bytes of a file show, for the common formats; ``None`` if they show none."""
    for prefix, mime in _PREFIXES:
        if head.startswith(prefix):
            return mime
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"avif", b"avis"):
            return "image/avif"
        return "image/heic" if brand in (b"heic", b"heix", b"mif1", b"msf1") else "video/mp4"
    return _sniff_markup(head)


def _sniff_markup(head: bytes) -> str | None:
    text = head.removeprefix(b"\xef\xbb\xbf").lstrip()
    if _HTML_START.match(head.removeprefix(b"\xef\xbb\xbf")):
        return "text/html"
    lowered = text[:HEAD_BYTES].lower()
    if lowered.startswith((b"<svg", b"<?xml")) and b"<svg" in lowered:
        return "image/svg+xml"
    return "application/xml" if lowered.startswith(b"<?xml") else None


def normalize_type(declared: str | None) -> str:
    """A ``Content-Type`` value as a bare, lower-case type (``"IMAGE/PNG; charset=x"`` is ``"image/png"``)."""
    bare = (declared or "").split(";", 1)[0].strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*", bare):
        return GENERIC
    return _ALIASES.get(bare, bare)


def _honest(declared: str, sniffed: str) -> bool:
    """Whether a file whose bytes show ``sniffed`` may be declared as ``declared``."""
    return (
        declared == sniffed
        or declared in _ALSO.get(sniffed, ())
        or (sniffed == "application/zip" and declared.endswith("+zip"))
    )


@dataclass(frozen=True)
class TypeRules:
    """Which types an input accepts: the entries of an HTML ``accept`` attribute that name a type.

    ``"image/png"`` is one type, ``"image/*"`` is every image type except SVG, ``".pdf"`` is whatever
    type that extension has. No entries: any type.
    """

    patterns: tuple[str, ...] = ()

    @classmethod
    def parse(cls, accept: Iterable[str] | str | None) -> TypeRules:
        """Rules for an ``accept=`` value, a type or extension or a list of them.

        Raises:
            ValueError: an entry is neither a type (``image/png``, ``image/*``) nor a known extension.
        """
        entries = [accept] if isinstance(accept, str) else list(accept or ())
        patterns: list[str] = []
        for raw in entries:
            entry = raw.strip().lower()
            if entry.startswith("."):
                guessed = mimetypes.guess_type("x" + entry, strict=False)[0]
                if guessed is None:
                    raise ValueError(f"accept: no known type for the extension {raw!r}; list its type instead")
                entry = guessed
            elif not re.fullmatch(r"[a-z0-9][a-z0-9!#$&^_.+-]*/(?:\*|[a-z0-9][a-z0-9!#$&^_.+-]*)", entry):
                raise ValueError(f"accept: {raw!r} is not a type such as 'image/png' or 'image/*', or an extension")
            patterns.append(_ALIASES.get(entry, entry))
        return cls(tuple(dict.fromkeys(patterns)))

    @property
    def open(self) -> bool:
        """True if any type is accepted."""
        return not self.patterns

    def allows(self, content_type: str) -> bool:
        """Whether ``content_type`` (a bare type) is accepted. Wildcards never take in HTML or SVG."""
        if self.open or content_type in self.patterns:
            return True
        if content_type in ACTIVE_TYPES:
            return False
        return f"{content_type.split('/', 1)[0]}/*" in self.patterns


@dataclass(frozen=True)
class UploadRule:
    """What one file input accepts: its types and its size. The page renders it into the input (for the
    browser's convenience) and the server keeps its own copy, which is the one that counts."""

    types: TypeRules = TypeRules()
    max_size: int | None = None

    def to_attr(self) -> str:
        """The rule as the JSON the browser runtime reads from ``data-rw-upload``."""
        return json.dumps({"accept": list(self.types.patterns), "max": self.max_size}, separators=(",", ":"))

    @classmethod
    def from_attr(cls, text: str) -> UploadRule:
        """The rule in ``text``; a malformed one is the strictest there is: nothing is accepted."""
        try:
            data = json.loads(text)
            patterns, size = tuple(map(str, data["accept"])), data["max"]
            return cls(TypeRules(patterns), size if isinstance(size, int) and size > 0 else None)
        except (ValueError, KeyError, TypeError):
            return cls(TypeRules(("-/-",)), 1)


def check_type(declared: str | None, head: bytes, rules: TypeRules) -> str:
    """The type of a file, if its declared type is accepted and its first bytes agree with it.

    A file declared as a type with a recognisable signature (PNG, JPEG, PDF, ZIP, ...) must start the way
    that type does; text types must hold no NUL bytes; and whatever the declared type, a file that starts
    like HTML or SVG is that, and is accepted only where HTML or SVG is. A file declared as
    ``application/octet-stream`` (what browsers send for extensions they do not know) takes the type of its
    bytes, or is accepted only if the rules are open or name that generic type.

    Raises:
        UnsupportedTypeError: the type is not accepted, or the bytes show another type.
    """
    kind = normalize_type(declared)
    shown = sniff(head)
    generic = kind == GENERIC
    if not generic and not rules.allows(kind):
        raise UnsupportedTypeError(Message("rw.upload.type_not_accepted", type=kind))
    if shown is not None and not generic and not _honest(kind, shown):
        raise UnsupportedTypeError(Message("rw.upload.content_mismatch"))
    if shown is None and not generic and kind in _SNIFFABLE:
        raise UnsupportedTypeError(Message("rw.upload.content_mismatch"))
    if shown is None and _TEXTUAL.match(kind) and b"\x00" in head:
        raise UnsupportedTypeError(Message("rw.upload.content_mismatch"))
    effective = shown if generic and shown is not None else kind
    if not rules.allows(effective):
        raise UnsupportedTypeError(Message("rw.upload.type_not_accepted", type=effective))
    return effective


_UNWANTED = {
    "Cc",
    "Cf",
    "Cs",
    "Co",
    "Cn",
    "Zl",
    "Zp",
}  # control, format (bidi overrides), surrogate, unassigned, line breaks


def clean_name(raw: str, limit: int = 120) -> str:
    """A client's file name as harmless text: no directories, no control or direction-changing characters.

    The result is for showing and for download headers. It is never used as a path: the file is stored
    under a key the server makes up.
    """
    name = unicodedata.normalize("NFC", raw).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if unicodedata.category(c) not in _UNWANTED).strip(" .")
    if len(name) > limit:
        stem, dot, extension = name.rpartition(".")
        keep_extension = bool(dot) and 0 < len(extension) <= 16
        name = f"{stem[: limit - len(extension) - 1]}.{extension}" if keep_extension else name[:limit]
    return name or "file"


def content_disposition(name: str, content_type: str) -> str:
    """The ``Content-Disposition`` for serving a stored file: inline only for a short list of safe types."""
    kind = "inline" if content_type in INLINE_TYPES else "attachment"
    fallback = "".join(c if " " <= c <= "~" and c not in '"\\%;' else "_" for c in name) or "file"
    return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"
