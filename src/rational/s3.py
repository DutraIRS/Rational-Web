"""S3-compatible storage (AWS S3, MinIO, Cloudflare R2, Backblaze B2) without boto3.

::

    app = App(storage=S3Storage("my-bucket", region="eu-west-1"))            # AWS; keys from AWS_* variables
    app = App(storage=S3Storage("uploads", endpoint_url="http://localhost:9000",
                                access_key="minioadmin", secret_key="minioadmin"))   # MinIO

Requests are signed with AWS Signature Version 4 (:class:`SigV4`) and sent with ``httpx``
(``pip install "rational[s3]"``). A file that fits in one part is stored with a single ``PUT``; a larger one
with a multipart upload, a part at a time, so that memory use stays at one part. A failed upload is
aborted, which leaves nothing in the bucket.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import re
from collections.abc import AsyncIterable, AsyncIterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit
from xml.sax.saxutils import escape

import anyio

from .filetypes import content_disposition
from .storage import check_key

INSTALL = 'pip install "rational[s3]"'
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
UNSIGNED_PAYLOAD = "UNSIGNED-PAYLOAD"
MIN_PART_BYTES = 5 * 1024 * 1024  # what S3 requires of every part but the last
MAX_PRESIGN_SECONDS = 7 * 24 * 3600


class StorageError(Exception):
    """The storage service refused a request or could not be reached."""


def _now() -> datetime:
    return datetime.now(UTC)


def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


def sha256_hex(data: bytes) -> str:
    """The SHA-256 digest of ``data``, as hex text."""
    return hashlib.sha256(data).hexdigest()


def uri_encode(text: str, *, keep_slash: bool = False) -> str:
    """Percent-encode as Signature Version 4 requires: only ``A-Z a-z 0-9 - _ . ~`` stay (and ``/`` in a path)."""
    return quote(text, safe="-_.~/" if keep_slash else "-_.~")


def canonical_query(query: Mapping[str, str] | Sequence[tuple[str, str]]) -> str:
    """The query string in canonical form: encoded, sorted by name then value, ``name=`` for a bare name."""
    pairs = query.items() if isinstance(query, Mapping) else query
    return "&".join(f"{k}={v}" for k, v in sorted((uri_encode(k), uri_encode(v)) for k, v in pairs))


class SigV4:
    """AWS Signature Version 4 for one service and region.

    The methods take the request's parts, so that the examples AWS publishes can be reproduced exactly.
    ``path`` is the object's path *before* encoding; it is encoded once, as S3 expects.
    """

    def __init__(self, access_key: str, secret_key: str, region: str, service: str = "s3") -> None:
        self.access_key = access_key
        self.secret_key = secret_key
        self.region = region
        self.service = service

    def scope(self, when: datetime) -> str:
        """The credential scope for ``when``: its date, the region, the service and ``aws4_request``."""
        return f"{when:%Y%m%d}/{self.region}/{self.service}/aws4_request"

    def signing_key(self, when: datetime) -> bytes:
        """The signing key for the date of ``when``, derived from the secret key."""
        key = _hmac(("AWS4" + self.secret_key).encode(), f"{when:%Y%m%d}")
        for part in (self.region, self.service, "aws4_request"):
            key = _hmac(key, part)
        return key

    def canonical_request(
        self,
        method: str,
        path: str,
        query: Mapping[str, str] | Sequence[tuple[str, str]],
        headers: Mapping[str, str],
        payload_hash: str,
    ) -> tuple[str, str]:
        """The canonical request, and the ``;``-joined names of the headers it signs (all of ``headers``)."""
        folded = {name.lower().strip(): " ".join(value.split()) for name, value in headers.items()}
        names = sorted(folded)
        block = "".join(f"{name}:{folded[name]}\n" for name in names)
        signed = ";".join(names)
        lines = [method, uri_encode(path, keep_slash=True), canonical_query(query), block, signed, payload_hash]
        return "\n".join(lines), signed

    def signature(self, when: datetime, canonical: str) -> str:
        """The hex signature of the ``canonical`` request, made at ``when``."""
        text = "\n".join(
            ["AWS4-HMAC-SHA256", f"{when:%Y%m%dT%H%M%SZ}", self.scope(when), sha256_hex(canonical.encode())]
        )
        return hmac.new(self.signing_key(when), text.encode(), hashlib.sha256).hexdigest()

    def authorization(
        self,
        method: str,
        path: str,
        query: Mapping[str, str] | Sequence[tuple[str, str]],
        headers: Mapping[str, str],
        payload_hash: str,
        when: datetime,
    ) -> str:
        """The ``Authorization`` header for a request that carries ``headers`` (every one of them is signed)."""
        canonical, signed = self.canonical_request(method, path, query, headers, payload_hash)
        credential = f"{self.access_key}/{self.scope(when)}"
        signature = self.signature(when, canonical)
        return f"AWS4-HMAC-SHA256 Credential={credential},SignedHeaders={signed},Signature={signature}"

    def presign(
        self,
        method: str,
        host: str,
        path: str,
        query: Mapping[str, str],
        *,
        expires: int,
        when: datetime,
        session_token: str | None = None,
    ) -> str:
        """The canonical query string of a presigned URL for ``method`` on ``host`` and ``path``, signature last."""
        params = {
            **query,
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self.access_key}/{self.scope(when)}",
            "X-Amz-Date": f"{when:%Y%m%dT%H%M%SZ}",
            "X-Amz-Expires": str(expires),
            "X-Amz-SignedHeaders": "host",
        }
        if session_token:
            params["X-Amz-Security-Token"] = session_token
        canonical, _ = self.canonical_request(method, path, params, {"host": host}, UNSIGNED_PAYLOAD)
        return f"{canonical_query(params)}&X-Amz-Signature={self.signature(when, canonical)}"


class S3Storage:
    """Files in an S3-compatible bucket, signed with Signature Version 4, over ``httpx``.

    ``endpoint_url`` is for services other than AWS (``"http://localhost:9000"`` for MinIO,
    ``"https://<account>.r2.cloudflarestorage.com"`` for R2, ``"https://s3.us-west-004.backblazeb2.com"`` for
    Backblaze), and then requests use path-style addresses (``endpoint/bucket/key``) unless ``path_style=False``.
    ``public_url`` is the address that browsers reach the service at, when it differs from the one the server
    uses (MinIO in a container, say): download links are made for it.

    Keys come from ``access_key`` and ``secret_key`` (and ``session_token``), else the ``AWS_ACCESS_KEY_ID``,
    ``AWS_SECRET_ACCESS_KEY`` and ``AWS_SESSION_TOKEN`` variables. The region comes from ``region``, else
    ``AWS_REGION``, else ``us-east-1`` (use ``"auto"`` for R2). ``prefix`` is put before every object name.
    ``part_size`` (at least 5 MiB) is the size of a multipart upload's parts, and the most that is held in
    memory per upload. ``client`` is an ``httpx.AsyncClient`` of your own, which is not closed with the app.

    Downloads are served by the service, from its own origin, with the type and ``Content-Disposition``
    that were stored with the file (``attachment`` except for a short list of safe types).

    Raises:
        ImportError: ``httpx`` is not installed.
        ValueError: there are no credentials, or an option is out of range.
    """

    def __init__(
        self,
        bucket: str,
        *,
        region: str | None = None,
        endpoint_url: str | None = None,
        public_url: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        session_token: str | None = None,
        prefix: str = "",
        path_style: bool | None = None,
        part_size: int = 8 * 1024 * 1024,
        timeout: float = 60.0,
        client: Any = None,
    ) -> None:
        try:
            import httpx  # noqa: F401 - checked now, so that a missing package fails when the app is made
        except ImportError as e:
            raise ImportError(f"S3Storage needs the httpx package: {INSTALL}") from e
        access_key = access_key or os.environ.get("AWS_ACCESS_KEY_ID")
        secret_key = secret_key or os.environ.get("AWS_SECRET_ACCESS_KEY")
        if not access_key or not secret_key:
            raise ValueError(
                "S3Storage needs access_key and secret_key, or AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY"
            )
        if part_size < MIN_PART_BYTES:
            raise ValueError("part_size must be at least 5 MiB, the smallest part S3 accepts")
        self.bucket = bucket
        self.region = region or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"
        self.prefix = prefix.lstrip("/")
        self.part_size = part_size
        self.timeout = timeout
        self.session_token = session_token or os.environ.get("AWS_SESSION_TOKEN")
        self.signer = SigV4(access_key, secret_key, self.region)
        endpoint = endpoint_url or f"https://s3.{self.region}.amazonaws.com"
        self.path_style = path_style if path_style is not None else bool(endpoint_url) or "." in bucket
        self._scheme, self._netloc = _split(endpoint)
        self._public = _split(public_url) if public_url else (self._scheme, self._netloc)
        self._client = client
        self._owns_client = client is None

    # -- requests --------------------------------------------------------------------------------------

    def _address(self, key: str, netloc: str) -> tuple[str, str]:
        """The ``Host`` and the unencoded path of the object ``key``."""
        name = self.prefix + check_key(key)
        if self.path_style:
            return netloc, f"/{self.bucket}/{name}"
        return f"{self.bucket}.{netloc}", f"/{name}"

    def _http(self) -> Any:
        if self._client is None:
            import httpx

            self._client = httpx.AsyncClient(timeout=self.timeout)
        return self._client

    def _prepare(
        self, method: str, key: str, query: Mapping[str, str], headers: Mapping[str, str], body: bytes
    ) -> tuple[str, dict[str, str]]:
        """The URL and signed headers of a request."""
        host, path = self._address(key, self._netloc)
        when = _now()
        signed = {
            **headers,
            "host": host,
            "x-amz-content-sha256": sha256_hex(body) if body else EMPTY_SHA256,
            "x-amz-date": f"{when:%Y%m%dT%H%M%SZ}",
        }
        if self.session_token:
            signed["x-amz-security-token"] = self.session_token
        signed["authorization"] = self.signer.authorization(
            method, path, query, signed, signed["x-amz-content-sha256"], when
        )
        url = f"{self._scheme}://{host}{uri_encode(path, keep_slash=True)}"
        return (f"{url}?{canonical_query(query)}" if query else url), signed

    async def _send(
        self,
        method: str,
        key: str,
        *,
        query: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        body: bytes = b"",
        ok: tuple[int, ...] = (200, 204),
    ) -> Any:
        url, signed = self._prepare(method, key, query or {}, headers or {}, body)
        try:
            response = await self._http().request(method, url, headers=signed, content=body)
        except Exception as e:
            raise StorageError(f"{method} {self.bucket}: {type(e).__name__}: {e}") from e
        if response.status_code not in ok:
            raise StorageError(f"{method} {self.bucket} answered HTTP {response.status_code}: {response.text[:200]}")
        return response

    # -- Storage ---------------------------------------------------------------------------------------

    async def put(self, key: str, chunks: AsyncIterable[bytes], *, content_type: str, name: str) -> int:
        """Upload ``chunks`` as the object ``key`` and return its size in bytes.

        Big files go up in parts, and a failed or cancelled upload is aborted.
        """
        headers = {
            "content-type": content_type,
            "content-disposition": content_disposition(name, content_type),
            "x-amz-meta-name": quote(name, safe=""),
        }
        pending, total = bytearray(), 0
        parts: list[str] = []
        upload_id: str | None = None
        try:
            async for chunk in chunks:
                total += len(chunk)
                pending += chunk
                while len(pending) > self.part_size:
                    upload_id = upload_id or await self._start(key, headers)
                    parts.append(await self._part(key, upload_id, len(parts) + 1, bytes(pending[: self.part_size])))
                    del pending[: self.part_size]
            if upload_id is None:
                await self._send("PUT", key, headers=headers, body=bytes(pending))
            else:
                parts.append(await self._part(key, upload_id, len(parts) + 1, bytes(pending)))
                await self._finish(key, upload_id, parts)
        except BaseException:
            if upload_id is not None:
                with anyio.CancelScope(shield=True), contextlib.suppress(StorageError):
                    await self._send("DELETE", key, query={"uploadId": upload_id})
            raise
        return total

    async def _start(self, key: str, headers: Mapping[str, str]) -> str:
        response = await self._send("POST", key, query={"uploads": ""}, headers=headers)
        found = re.search(r"<UploadId>([^<]+)</UploadId>", response.text)
        if found is None:
            raise StorageError("the service did not return an upload id")
        return found.group(1)

    async def _part(self, key: str, upload_id: str, number: int, data: bytes) -> str:
        response = await self._send("PUT", key, query={"partNumber": str(number), "uploadId": upload_id}, body=data)
        return str(response.headers.get("etag", ""))

    async def _finish(self, key: str, upload_id: str, etags: list[str]) -> None:
        listing = "".join(
            f"<Part><PartNumber>{n}</PartNumber><ETag>{escape(tag)}</ETag></Part>" for n, tag in enumerate(etags, 1)
        )
        body = f"<CompleteMultipartUpload>{listing}</CompleteMultipartUpload>".encode()
        response = await self._send("POST", key, query={"uploadId": upload_id}, body=body)
        if "<Error>" in response.text:  # S3 may answer 200 and fail while it assembles the parts
            raise StorageError(f"could not complete the upload: {response.text[:200]}")

    async def open(self, key: str) -> AsyncIterator[bytes]:
        """Stream the bytes of the object ``key``.

        Raises ``FileNotFoundError`` if there is no such object and ``StorageError`` if the service fails.
        """
        url, signed = self._prepare("GET", key, {}, {}, b"")
        try:
            async with self._http().stream("GET", url, headers=signed) as response:
                if response.status_code == 404:
                    raise FileNotFoundError(key)
                if response.status_code != 200:
                    raise StorageError(f"GET {self.bucket} answered HTTP {response.status_code}")
                async for chunk in response.aiter_bytes(64 * 1024):
                    yield chunk
        except (FileNotFoundError, StorageError):
            raise
        except Exception as e:
            raise StorageError(f"GET {self.bucket}: {type(e).__name__}: {e}") from e

    async def delete(self, key: str) -> None:
        """Delete the object ``key``. A missing object is not an error."""
        await self._send("DELETE", key, ok=(200, 204, 404))

    def url(self, key: str, *, expires: int = 3600) -> str:
        """A presigned ``GET`` link that works for ``expires`` seconds (at most seven days)."""
        if not 1 <= expires <= MAX_PRESIGN_SECONDS:
            raise ValueError("expires must be between 1 second and 7 days")
        scheme, netloc = self._public
        host, path = self._address(key, netloc)
        query = self.signer.presign(
            "GET", host, path, {}, expires=expires, when=_now(), session_token=self.session_token
        )
        return f"{scheme}://{host}{uri_encode(path, keep_slash=True)}?{query}"

    async def close(self) -> None:
        """Close the HTTP client, if this storage created it."""
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None


def _split(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"not an http(s) address: {url!r}")
    return parts.scheme, parts.netloc
