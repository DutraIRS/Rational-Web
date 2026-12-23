"""Passwords, tokens, signing and encryption, with safe defaults.

Everything here uses the standard library except encryption, which needs the ``cryptography``
package (``pip install "rational[crypto]"``):

* :func:`hash_password` / :func:`verify_password`: scrypt with a random salt per password, and
  :func:`ahash_password` / :func:`averify_password` to use them without stopping the event loop.
* :class:`Tokens`: JSON Web Tokens signed with HMAC-SHA256 (``HS256``), with expiry, for APIs and
  mobile clients. :meth:`Tokens.authenticator` plugs them into ``app.authenticate``.
* :class:`Signer`: tamper-proof (not secret) values, optionally expiring: signed cookies, links in
  emails, unsubscribe tokens.
* :class:`Box`: authenticated encryption (AES-256-GCM) for values the client must not read.

Secrets must be long and random: ``python -c "import secrets; print(secrets.token_urlsafe(32))"``.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

from .concurrency import maybe_await

if TYPE_CHECKING:
    from .context import Context

MIN_SECRET_BYTES = 32
# OWASP rates these settings equal to n=2**17, p=1, at an eighth of the memory (16 MiB per password).
_SCRYPT = {"n": 2**14, "r": 8, "p": 5}
_SCRYPT_MAX_MEMORY = 256 * 1024 * 1024  # verifies passwords hashed with stronger settings too
# Hashing is slow and memory-hungry on purpose, so a burst of sign-ins waits here instead of exhausting the server.
_hashing = ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1), thread_name_prefix="rational-password")


class InvalidToken(ValueError):  # noqa: N818 - reads naturally: except InvalidToken
    """A token or signed value that is malformed, forged or expired."""


def same_text(a: str, b: str) -> bool:
    """``a == b`` in constant time, for any text: a forged value with non-ASCII characters is just unequal.

    ``hmac.compare_digest`` raises ``TypeError`` for such strings, which would turn a tampered
    cookie, token or header into a server error.
    """
    return hmac.compare_digest(_encoded(a), _encoded(b))


def _encoded(text: str) -> bytes:
    return text.encode("utf-8", "surrogatepass")


def secret_bytes(secret: str | bytes, what: str) -> bytes:
    """``secret`` as bytes. Raises ``ValueError``, naming ``what`` needs it, if it is too short to sign with."""
    key = secret.encode() if isinstance(secret, str) else bytes(secret)
    if len(key) < MIN_SECRET_BYTES:
        raise ValueError(f"{what} needs a secret of at least {MIN_SECRET_BYTES} bytes; use secrets.token_urlsafe(32)")
    return key


def b64url_encode(data: bytes) -> str:
    """``data`` as base64url text without padding (RFC 4648, section 5), as JSON Web Tokens use it."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    """The bytes that base64url ``text`` (padded or not) stands for.

    Raises:
        InvalidToken: ``text`` is not base64url (``InvalidToken`` is a ``ValueError``).
    """
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, TypeError) as e:
        raise InvalidToken("malformed") from e


def es256_jwt(key: Any, claims: dict[str, Any], **header: str) -> str:
    """``claims`` as a JSON Web Token signed with ``key``, a P-256 private key of the ``cryptography`` package."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    parts = ({"alg": "ES256", **header}, claims)
    signing_input = ".".join(b64url_encode(json.dumps(part, separators=(",", ":")).encode()) for part in parts)
    r, s = decode_dss_signature(key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256())))
    # A JWT carries the raw r || s, not DER (RFC 7518, 3.4).
    return f"{signing_input}.{b64url_encode(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


# -- passwords ----------------------------------------------------------------------------------------


def hash_password(password: str) -> str:
    """``scrypt$n$r$p$<salt>$<hash>``: store this, never the password.

    Slow on purpose (a quarter of a second or so): in ``async`` code use :func:`ahash_password`.
    """
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(_encoded(password), salt=salt, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    """True if ``password`` matches ``stored``. Takes the same time whether or not it matches.

    Pass ``None`` when there is no such user: it does the same work and returns ``False``, so the
    time a failed sign-in takes does not tell who has an account. Slow on purpose: in ``async``
    code use :func:`averify_password`.
    """
    if not stored or not stored.startswith("scrypt$"):  # no such user, or one without a password: as slow
        hash_password(password)
        return False
    try:
        _scheme, n, r, p, salt, digest = stored.split("$")
        candidate = hashlib.scrypt(
            _encoded(password), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), maxmem=_SCRYPT_MAX_MEMORY
        )
        return hmac.compare_digest(candidate, bytes.fromhex(digest))
    except (ValueError, TypeError, OverflowError):
        return False


async def ahash_password(password: str) -> str:
    """:func:`hash_password` on a worker thread, so other requests keep running meanwhile."""
    return await asyncio.get_running_loop().run_in_executor(_hashing, hash_password, password)


async def averify_password(password: str, stored: str | None) -> bool:
    """:func:`verify_password` on a worker thread, so other requests keep running meanwhile."""
    return await asyncio.get_running_loop().run_in_executor(_hashing, verify_password, password, stored)


def password_needs_rehash(stored: str) -> bool:
    """True if ``stored`` used other parameters than today's: re-hash it after a successful sign-in."""
    parts = stored.split("$")
    return len(parts) != 6 or parts[0] != "scrypt" or parts[1:4] != [str(v) for v in _SCRYPT.values()]


# -- signing ---------------------------------------------------------------------------------------------


class Signer:
    """Sign values so they cannot be altered (they stay readable). ``max_age`` rejects old ones.

    ``salt`` separates purposes: a value signed for one purpose is invalid for another.
    ``extra_secrets`` are older keys that still verify (secret-key rotation): new values are
    always signed with ``secret``.
    """

    def __init__(
        self, secret: str | bytes, *, salt: str = "rational.signer", extra_secrets: Sequence[str | bytes] = ()
    ) -> None:
        self._keys = [
            hmac.new(secret_bytes(s, "Signer"), salt.encode(), hashlib.sha256).digest()
            for s in (secret, *extra_secrets)
        ]

    def _macs(self, payload: bytes) -> list[str]:
        return [b64url_encode(hmac.new(key, payload, hashlib.sha256).digest()) for key in self._keys]

    def sign(self, value: Any) -> str:
        """A URL-safe string carrying ``value`` (any JSON data) and when it was signed."""
        payload = b64url_encode(json.dumps([int(time.time()), value], separators=(",", ":")).encode())
        return f"{payload}.{self._macs(payload.encode())[0]}"

    def unsign(self, token: str, *, max_age: float | None = None) -> Any:
        """The value, if ``token`` is intact (and younger than ``max_age`` seconds); else ``InvalidToken``."""
        payload, _, mac = token.rpartition(".")
        if not payload or not any(same_text(mac, candidate) for candidate in self._macs(_encoded(payload))):
            raise InvalidToken("bad signature")
        try:
            signed_at, value = json.loads(b64url_decode(payload))
        except (ValueError, TypeError) as e:
            raise InvalidToken("malformed") from e
        if max_age is not None and time.time() - signed_at > max_age:
            raise InvalidToken("expired")
        return value


# -- encryption -------------------------------------------------------------------------------------------


_SEALED_AT = "rw.sealed_at"


class Box:
    """Encrypt values the client may hold but must not read or change (AES-256-GCM).

    Needs ``pip install "rational[crypto]"``. The key is derived from ``secret`` with HKDF.
    """

    def __init__(
        self, secret: str | bytes, *, salt: str = "rational.box", extra_secrets: Sequence[str | bytes] = ()
    ) -> None:
        try:
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        except ImportError as e:
            raise ImportError('Box needs the cryptography package: pip install "rational[crypto]"') from e
        keys = [
            HKDF(algorithm=hashes.SHA256(), length=32, salt=salt.encode(), info=b"rational.box").derive(
                secret_bytes(s, "Box")
            )
            for s in (secret, *extra_secrets)
        ]
        self._aeads = [AESGCM(key) for key in keys]  # the first encrypts; all of them decrypt

    def seal(self, value: Any, *, dated: bool = False) -> str:
        """Encrypt any JSON data into a URL-safe string. ``dated`` puts the time inside, for ``open(max_age=...)``."""
        nonce = secrets.token_bytes(12)
        if dated:
            value = {_SEALED_AT: int(time.time()), "value": value}
        data = self._aeads[0].encrypt(nonce, json.dumps(value, separators=(",", ":")).encode(), None)
        return b64url_encode(nonce + data)

    def open(self, token: str, *, max_age: float | None = None) -> Any:
        """The value sealed in ``token``; ``InvalidToken`` if it was altered or sealed with another key, or
        (``max_age``, in seconds) if it is older than that or was not sealed with ``dated=True``."""
        value = self._decrypted(token)
        sealed_at = value.get(_SEALED_AT) if isinstance(value, dict) else None
        if max_age is not None and (sealed_at is None or time.time() - sealed_at > max_age):
            raise InvalidToken("expired")
        return value if sealed_at is None else value["value"]

    def _decrypted(self, token: str) -> Any:
        from cryptography.exceptions import InvalidTag

        raw = b64url_decode(token)
        if len(raw) < 13:
            raise InvalidToken("malformed")
        for aead in self._aeads:
            try:
                return json.loads(aead.decrypt(raw[:12], raw[12:], None))
            except InvalidTag:
                continue
            except ValueError as e:
                raise InvalidToken("malformed") from e
        raise InvalidToken("cannot decrypt")


# -- JSON Web Tokens ------------------------------------------------------------------------------------------


class Tokens:
    """Issue and verify JSON Web Tokens (HS256) for API clients::

        tokens = Tokens(SECRET, issuer="shop", ttl=3600)
        token = tokens.issue(str(user.id), role="admin")
        claims = tokens.verify(token)  # {"sub": "42", "role": "admin", "iat": ..., "exp": ..., "iss": "shop"}

    Only ``HS256`` is accepted (never ``none`` or another algorithm named by the token itself).
    """

    def __init__(
        self,
        secret: str | bytes,
        *,
        issuer: str | None = None,
        ttl: float = 3600,
        leeway: float = 30,
        extra_secrets: Sequence[str | bytes] = (),
    ) -> None:
        self._keys = [secret_bytes(s, "Tokens") for s in (secret, *extra_secrets)]
        self._key = self._keys[0]
        self.issuer = issuer
        self.ttl = ttl
        self.leeway = leeway

    def issue(self, subject: str, *, ttl: float | None = None, **claims: Any) -> str:
        """A signed token for ``subject`` with ``claims``, valid for ``ttl`` seconds (default: ``self.ttl``)."""
        now = int(time.time())
        lifetime = self.ttl if ttl is None else ttl
        body: dict[str, Any] = {**claims, "sub": subject, "iat": now, "exp": now + int(lifetime)}
        if self.issuer is not None:
            body["iss"] = self.issuer
        header = b64url_encode(b'{"alg":"HS256","typ":"JWT"}')
        payload = b64url_encode(json.dumps(body, separators=(",", ":")).encode())
        signing_input = f"{header}.{payload}".encode()
        return f"{header}.{payload}.{b64url_encode(hmac.new(self._key, signing_input, hashlib.sha256).digest())}"

    def verify(self, token: str) -> dict[str, Any]:
        """The token's claims; ``InvalidToken`` if it is forged, malformed, expired or from another issuer."""
        try:
            header_b64, payload_b64, mac = token.split(".")
        except ValueError as e:
            raise InvalidToken("malformed") from e
        signed = _encoded(f"{header_b64}.{payload_b64}")
        expected = [b64url_encode(hmac.new(key, signed, hashlib.sha256).digest()) for key in self._keys]
        if not any(same_text(mac, candidate) for candidate in expected):
            raise InvalidToken("bad signature")
        try:
            header, claims = json.loads(b64url_decode(header_b64)), json.loads(b64url_decode(payload_b64))
        except ValueError as e:
            raise InvalidToken("malformed") from e
        if not isinstance(header, dict) or header.get("alg") != "HS256" or not isinstance(claims, dict):
            raise InvalidToken("unsupported token")
        now = time.time()
        if not isinstance(claims.get("exp"), (int, float)) or now > claims["exp"] + self.leeway:
            raise InvalidToken("expired")
        if isinstance(claims.get("nbf"), (int, float)) and now < claims["nbf"] - self.leeway:
            raise InvalidToken("not valid yet")
        if self.issuer is not None and claims.get("iss") != self.issuer:
            raise InvalidToken("wrong issuer")
        return claims

    def authenticator(
        self, load_user: Callable[[dict[str, Any]], Any] | None = None
    ) -> Callable[[Context], Awaitable[Any]]:
        """For ``app.authenticate``: a bearer token in ``Authorization`` signs the caller in.

        ``load_user(claims)`` (sync or async) turns claims into your user object; without it the
        claims themselves are the user. Requests without a token fall back to the session's user.
        """

        async def authenticate(ctx: Context) -> Any:
            request = ctx.request
            header = request.headers.get("authorization", "") if request is not None else ""
            if header[:7].lower() != "bearer ":
                session = ctx.peek_session()
                return None if session is None else session.user
            try:
                claims = self.verify(header[7:].strip())
            except InvalidToken:
                return None
            return claims if load_user is None else await maybe_await(load_user(claims))

        return authenticate
