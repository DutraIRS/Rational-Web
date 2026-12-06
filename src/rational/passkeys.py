"""Passkeys: signing in with the phone's or computer's lock (fingerprint, face, PIN), with no password (WebAuthn).

::

    passkeys = Passkeys(app, origin="https://shop.example")      # pip install "rational[crypto]"

    # On a page for a signed-in user: a button that makes a passkey
    passkeys.register_button("Add a passkey", user_id=user.id, user_name=user.email, on_passkey=self.added)

    async def added(self, response: dict):
        try:
            key = await passkeys.verify_registration(response, user_id=self.context.user.id)
        except PasskeyError as e:
            self.error = str(e)                          # cancelled, or not right: a new render, a new try
            return
        await save_passkey(self.context.user, key)       # key.credential_id, key.public_key, key.sign_count

    # On the sign-in page: a button that signs in with one
    passkeys.sign_in_button("Sign in with a passkey", on_passkey=self.signed_in)

    async def signed_in(self, response: dict):
        key = await find_passkey(passkeys.credential_id(response))      # None if unknown
        try:
            count = await passkeys.verify_sign_in(response, key)
        except PasskeyError as e:
            self.error = str(e)
            return
        await update_sign_count(key, count)
        self.context.session.login(key.user_id)

The browser asks for the fingerprint or PIN as the button is clicked, with options the page rendered; the
server then checks the answer: a challenge it signed (once, for a few minutes), the site's address and the
signature of the device's key. The private key never leaves the device, so there is nothing to steal from
the server and nothing to type into a fake site.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import struct
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from .rendering import h
from .security import InvalidToken, Signer
from .stores import KeyValueStore, MemorySessionDriver, PersistentSessionStore, claim_once

if TYPE_CHECKING:
    from .app import App
    from .rendering.nodes import Node

ES256, EDDSA, RS256 = -7, -8, -257  # COSE algorithm numbers, in the order the browser should prefer them
FLAG_USER_PRESENT, FLAG_USER_VERIFIED, FLAG_BACKED_UP, FLAG_CREDENTIAL = 0x01, 0x04, 0x10, 0x40


class PasskeyError(ValueError):
    """A passkey answer that cannot be accepted. Its message is fit to show to the person."""


@dataclass(frozen=True)
class Passkey:
    """A passkey of a user, to store: look it up by ``credential_id`` when someone signs in with it.

    ``public_key`` is the device's public key (COSE, base64url); ``sign_count`` the device's counter, which
    :meth:`Passkeys.verify_sign_in` returns anew. ``backed_up`` says the passkey is synced (iCloud Keychain,
    Google Password Manager), so losing the device does not lose it.
    """

    credential_id: str
    public_key: str
    sign_count: int = 0
    user_id: Any = None
    transports: tuple[str, ...] = ()
    backed_up: bool = False
    name: str = field(default="", compare=False)


class Passkeys:
    """Making passkeys and signing in with them.

    ``origin`` is the site's address as the browser shows it, such as ``"https://shop.example"``; while
    developing, ``"http://localhost:8000"`` (browsers refuse passkeys on an IP address like 127.0.0.1).
    ``rp_id`` is the domain the passkeys belong to: by default the origin's host; a parent domain
    (``"shop.example"`` for ``"https://www.shop.example"``) lets its subdomains share them, listed in
    ``extra_origins``. ``rp_name`` is the site's name in the browser's dialog (default: the app's title). A
    rendered button's challenge is valid for ``challenge_ttl`` seconds and works once.

    Raises:
        ValueError: ``origin`` is not an ``https://`` address (or ``http://localhost``).
    """

    def __init__(
        self,
        app: App,
        *,
        origin: str,
        rp_id: str | None = None,
        rp_name: str | None = None,
        extra_origins: Sequence[str] = (),
        challenge_ttl: float = 15 * 60,
        store: KeyValueStore | None = None,
    ) -> None:
        if store is None:
            sessions = app.sessions
            store = sessions.driver if isinstance(sessions, PersistentSessionStore) else MemorySessionDriver()
        origins = tuple(o.rstrip("/") for o in (origin, *extra_origins))
        for address in origins:
            parsed = urlsplit(address)
            local = parsed.scheme == "http" and parsed.hostname == "localhost"
            if not (parsed.scheme == "https" or local) or not parsed.hostname or parsed.path:
                raise ValueError(f"{address!r}: give the site's address, like https://shop.example")
        self.app = app
        self.origins = origins
        self.rp_id = rp_id or urlsplit(origins[0]).hostname or ""
        self.rp_name = rp_name or app.title
        self.challenge_ttl = challenge_ttl
        self.store: KeyValueStore = store

    # -- the buttons -----------------------------------------------------------------------------------

    def register_button(
        self,
        label: str,
        *,
        user_id: Any,
        user_name: str,
        display_name: str | None = None,
        exclude: Sequence[Passkey] = (),
        on_passkey: Callable[..., Any],
        **attrs: Any,
    ) -> Node:
        """A button that makes a passkey for the signed-in user. ``exclude`` lists their passkeys, so a device
        that has one says so instead of making another. ``on_passkey`` receives the browser's answer: give it
        to :meth:`verify_registration`."""
        options = {
            "rp": {"name": self.rp_name, "id": self.rp_id},
            "user": {"id": _b64(_user_handle(user_id)), "name": user_name, "displayName": display_name or user_name},
            "challenge": self._challenge("create", user_id),
            "pubKeyCredParams": [{"type": "public-key", "alg": alg} for alg in (ES256, EDDSA, RS256)],
            "timeout": 120_000,
            "excludeCredentials": [_descriptor(key) for key in exclude],
            "authenticatorSelection": {"residentKey": "required", "userVerification": "required"},
            "attestation": "none",
        }
        return self._button(label, "create", options, on_passkey, attrs)

    def sign_in_button(
        self, label: str, *, allow: Sequence[Passkey] = (), on_passkey: Callable[..., Any], **attrs: Any
    ) -> Node:
        """A button that signs in with a passkey. Without ``allow``, the browser lists the passkeys it has for
        this site, so no email is needed first. ``on_passkey`` receives the answer: look up its
        :meth:`credential_id` and give both to :meth:`verify_sign_in`."""
        options = {
            "challenge": self._challenge("get", None),
            "timeout": 120_000,
            "userVerification": "required",
            "allowCredentials": [_descriptor(key) for key in allow],
            "rpId": self.rp_id,
        }
        return self._button(label, "get", options, on_passkey, attrs)

    def _button(
        self, label: str, mode: str, options: dict[str, Any], handler: Callable[..., Any], attrs: dict[str, Any]
    ) -> Node:
        spec = json.dumps({"mode": mode, "options": options}, separators=(",", ":"))
        return h("button", label, type="button", data_rw_passkey=spec, on_passkey=handler, **attrs)

    # -- checking the answers --------------------------------------------------------------------------

    async def verify_registration(self, response: dict[str, Any], *, user_id: Any) -> Passkey:
        """The new passkey in the browser's ``response`` for ``user_id``, checked. Store it.

        Raises:
            PasskeyError: the person cancelled, or the answer is not right (another site, another user, an
                old or used challenge, a key type that is not supported).
        """
        client, _ = self._client_data(response, "webauthn.create")
        await self._use_challenge(client, "create", user_id)
        attestation = _cbor(_unb64(_field(response, "attestationObject")))
        if not isinstance(attestation, dict) or not isinstance(attestation.get("authData"), bytes):
            raise PasskeyError(MALFORMED)
        auth = _AuthData.parse(attestation["authData"])
        self._check_auth(auth, client)
        if auth.credential_id is None or auth.public_key is None:
            raise PasskeyError("The passkey's answer has no key.")
        _public_key(auth.public_key)  # a key type we can check signatures with, or PasskeyError now
        transports = response.get("response", {}).get("transports") or ()
        return Passkey(
            credential_id=_b64(auth.credential_id),
            public_key=_b64(auth.public_key),
            sign_count=auth.sign_count,
            user_id=user_id,
            transports=tuple(t for t in transports if isinstance(t, str)),
            backed_up=bool(auth.flags & FLAG_BACKED_UP),
        )

    def credential_id(self, response: dict[str, Any]) -> str | None:
        """Which passkey the browser signed in with (look it up among your stored ones), or ``None``."""
        value = response.get("id") if isinstance(response, dict) else None
        return value if isinstance(value, str) and value else None

    async def verify_sign_in(self, response: dict[str, Any], passkey: Passkey | None) -> int:
        """Check a sign-in answer against the stored ``passkey`` (``None`` when its id is unknown). Returns the
        device's new counter: store it in place of ``passkey.sign_count``.

        Raises:
            PasskeyError: cancelled, unknown passkey, wrong signature, old or used challenge, or a counter that
                went backwards (a copied key).
        """
        client, client_raw = self._client_data(response, "webauthn.get")
        if passkey is None or passkey.credential_id != self.credential_id(response):
            raise PasskeyError("This passkey is not known here.")
        await self._use_challenge(client, "get", None)
        auth_raw = _unb64(_field(response, "authenticatorData"))
        auth = _AuthData.parse(auth_raw)
        self._check_auth(auth, client)
        signed = auth_raw + hashlib.sha256(client_raw).digest()
        if not _verify_signature(_unb64(passkey.public_key), _unb64(_field(response, "signature")), signed):
            raise PasskeyError("The passkey's signature is not right.")
        handle = response.get("response", {}).get("userHandle")
        if handle and passkey.user_id is not None and _unb64(handle) != _user_handle(passkey.user_id):
            raise PasskeyError("This passkey belongs to another account.")
        if (auth.sign_count or passkey.sign_count) and auth.sign_count <= passkey.sign_count:
            raise PasskeyError("This passkey may have been copied; use another way to sign in.")
        return auth.sign_count

    # -- internals ---------------------------------------------------------------------------------------

    def _signer(self) -> Signer:
        return self.app.signer("rational.passkeys")

    def _challenge(self, purpose: str, user_id: Any) -> str:
        token = self._signer().sign([purpose, None if user_id is None else str(user_id), secrets.token_hex(8)])
        return _b64(token.encode())

    async def _use_challenge(self, client: dict[str, Any], purpose: str, user_id: Any) -> None:
        try:
            token = _unb64(client.get("challenge", "")).decode()
            kind, for_user, _nonce = self._signer().unsign(token, max_age=self.challenge_ttl)
        except (InvalidToken, ValueError, TypeError):
            raise PasskeyError("This passkey request has expired; try again.") from None
        if kind != purpose or for_user != (None if user_id is None else str(user_id)):
            raise PasskeyError("This passkey request was for something else; try again.")
        if not await claim_once(
            self.store, f"rational:passkey:{hashlib.sha256(token.encode()).hexdigest()}", self.challenge_ttl
        ):
            raise PasskeyError("This passkey request was already used; try again.")

    def _client_data(self, response: dict[str, Any], kind: str) -> tuple[dict[str, Any], bytes]:
        if not isinstance(response, dict):
            raise PasskeyError(MALFORMED)
        if "error" in response:
            if response.get("error") == "NotAllowedError":
                raise PasskeyError("The passkey was cancelled or timed out.")
            if response.get("error") == "InvalidStateError":
                raise PasskeyError("This device already has a passkey for your account.")
            if response.get("error") == "NotSupportedError":
                raise PasskeyError("This browser cannot use passkeys.")
            raise PasskeyError("The passkey could not be used.")
        raw = _unb64(_field(response, "clientDataJSON"))
        try:
            client = json.loads(raw)
        except ValueError:
            raise PasskeyError(MALFORMED) from None
        if not isinstance(client, dict) or client.get("type") != kind:
            raise PasskeyError(MALFORMED)
        if client.get("origin") not in self.origins:
            raise PasskeyError("This passkey answer comes from another site.")
        return client, raw

    def _check_auth(self, auth: _AuthData, client: dict[str, Any]) -> None:
        if auth.rp_id_hash != hashlib.sha256(self.rp_id.encode()).digest():
            raise PasskeyError("This passkey belongs to another site.")
        if not auth.flags & FLAG_USER_PRESENT or not auth.flags & FLAG_USER_VERIFIED:
            raise PasskeyError("The device did not check that it was you (fingerprint, face or PIN).")


# -- the answer's parts ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _AuthData:
    rp_id_hash: bytes
    flags: int
    sign_count: int
    credential_id: bytes | None = None
    public_key: bytes | None = None  # the COSE key, as its CBOR bytes

    @classmethod
    def parse(cls, data: bytes) -> _AuthData:
        if len(data) < 37:
            raise PasskeyError(MALFORMED)
        rp_id_hash, flags, count = data[:32], data[32], struct.unpack(">I", data[33:37])[0]
        if not flags & FLAG_CREDENTIAL:
            return cls(rp_id_hash, flags, count)
        if len(data) < 55:
            raise PasskeyError(MALFORMED)
        length = struct.unpack(">H", data[53:55])[0]
        credential_id = data[55 : 55 + length]
        key_start = 55 + length
        _value, key_end = _cbor_item(data, key_start)
        return cls(rp_id_hash, flags, count, credential_id, data[key_start:key_end])


def _field(response: dict[str, Any], name: str) -> str:
    value = response.get("response", {}).get(name) if isinstance(response.get("response"), dict) else None
    if not isinstance(value, str):
        raise PasskeyError(MALFORMED)
    return value


def _descriptor(key: Passkey) -> dict[str, Any]:
    return {
        "type": "public-key",
        "id": key.credential_id,
        **({"transports": list(key.transports)} if key.transports else {}),
    }


def _user_handle(user_id: Any) -> bytes:
    """The user's id as the device keeps it: at most 64 bytes, and nothing personal (not an email)."""
    handle = str(user_id).encode()
    if len(handle) > 64:
        raise ValueError("a passkey's user id is at most 64 bytes; use the account's id, not its email")
    return handle


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, TypeError):
        raise PasskeyError(MALFORMED) from None


# -- CBOR, as much as WebAuthn uses (RFC 8949) -----------------------------------------------------------------


def _cbor(data: bytes) -> Any:
    value, end = _cbor_item(data, 0)
    if end != len(data):
        raise PasskeyError(MALFORMED)
    return value


MALFORMED = "The passkey's answer is malformed."


def _cbor_head(data: bytes, at: int) -> tuple[int, int, int, int]:
    """The major type, its additional info, its argument and where the item's content starts."""
    if at >= len(data):
        raise PasskeyError(MALFORMED)
    major, info = data[at] >> 5, data[at] & 0x1F
    if info < 24:
        return major, info, info, at + 1
    if info > 27:
        raise PasskeyError(MALFORMED)  # indefinite lengths and reserved values: not in WebAuthn
    size = 1 << (info - 24)
    if at + 1 + size > len(data):
        raise PasskeyError(MALFORMED)
    return major, info, int.from_bytes(data[at + 1 : at + 1 + size], "big"), at + 1 + size


def _cbor_item(data: bytes, at: int, depth: int = 0) -> tuple[Any, int]:
    if depth > 16:
        raise PasskeyError(MALFORMED)
    major, info, arg, at = _cbor_head(data, at)
    if major in (0, 1):
        return (arg if major == 0 else -1 - arg), at
    if major in (2, 3):
        if at + arg > len(data):
            raise PasskeyError(MALFORMED)
        raw = data[at : at + arg]
        try:
            return (raw if major == 2 else raw.decode("utf-8")), at + arg
        except UnicodeDecodeError:
            raise PasskeyError(MALFORMED) from None
    if major in (4, 5):
        return _cbor_container(data, at, depth, arg, as_map=major == 5)
    if major == 7 and info in (20, 21, 22):
        return {20: False, 21: True, 22: None}[info], at
    raise PasskeyError(MALFORMED)


def _cbor_container(data: bytes, at: int, depth: int, count: int, *, as_map: bool) -> tuple[Any, int]:
    items: list[Any] = []
    for _ in range(count * 2 if as_map else count):  # a map holds a key and a value per entry
        item, at = _cbor_item(data, at, depth + 1)
        items.append(item)
    if not as_map:
        return items, at
    try:
        return dict(zip(items[::2], items[1::2], strict=True)), at
    except TypeError:  # a key that cannot be a dict key (a list)
        raise PasskeyError(MALFORMED) from None


# -- keys and signatures (needs cryptography) ------------------------------------------------------------------


def _public_key(cose: bytes) -> tuple[int, Any]:
    try:
        from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
    except ImportError:  # pragma: no cover - depends on the environment
        raise ImportError('passkeys need the cryptography package: pip install "rational[crypto]"') from None
    key = _cbor(cose)
    if not isinstance(key, dict):
        raise PasskeyError("The passkey's key is malformed.")
    alg, kty = key.get(3), key.get(1)
    try:
        if alg == ES256 and kty == 2 and key.get(-1) == 1:  # EC2, P-256
            x, y = key[-2], key[-3]
            return alg, ec.EllipticCurvePublicNumbers(
                int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1()
            ).public_key()
        if alg == EDDSA and kty == 1 and key.get(-1) == 6:  # OKP, Ed25519
            return alg, ed25519.Ed25519PublicKey.from_public_bytes(key[-2])
        if alg == RS256 and kty == 3:
            n, e = key[-1], key[-2]
            return alg, rsa.RSAPublicNumbers(int.from_bytes(e, "big"), int.from_bytes(n, "big")).public_key()
    except (KeyError, TypeError, ValueError):
        raise PasskeyError("The passkey's key is malformed.") from None
    raise PasskeyError("This kind of passkey is not supported.")


def _verify_signature(cose: bytes, signature: bytes, signed: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, padding

    alg, key = _public_key(cose)
    try:
        if alg == ES256:
            key.verify(signature, signed, ec.ECDSA(hashes.SHA256()))
        elif alg == EDDSA:
            key.verify(signature, signed)
        else:
            key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        return False
    return True
