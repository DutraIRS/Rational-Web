"""Web push: notifications that reach a person's phone or computer when your site is not open (RFC 8030).

The browser gives a *subscription* (an address at its push service and two keys); the server encrypts each
message for it (RFC 8291) and signs the request with its VAPID key (RFC 8292). Make the key once::

    python -c "from rational.webpush import new_vapid_key; print(new_vapid_key())"

and keep it secret, like ``RATIONAL_SECRET_KEY``::

    web_push = WebPush(private_key=os.environ["VAPID_PRIVATE_KEY"], contact="mailto:admin@shop.example")
    await web_push.send(subscription, {"title": "Your order shipped", "url": "/orders/42"})

The pages need :class:`~rational.pwa.Pwa`: its service worker shows the notification. Most apps send through
:class:`~rational.notifications.Notifier`, which stores the subscriptions and forgets expired ones. Needs
``pip install "rational[crypto]"``.
"""

from __future__ import annotations

import fnmatch
import hashlib
import hmac
import json
import os
import struct
import time
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlsplit

from . import _http
from .errors import RationalError
from .security import b64url_decode, b64url_encode, es256_jwt

# The push services of Chrome, Edge, Firefox and Safari. A subscription comes from the browser, so its
# address is checked before the server sends anything to it.
PUSH_SERVICES = (
    "fcm.googleapis.com",
    "*.notify.windows.com",
    "updates.push.services.mozilla.com",
    "*.push.services.mozilla.com",
    "web.push.apple.com",
    "*.push.apple.com",
)
RECORD_SIZE = 4096
MAX_ENDPOINT = 1024  # what SQLNotificationStore holds


class PushError(RationalError):
    """A push could not be sent: the subscription is malformed or not at a known push service, or the
    service refused it. ``gone`` is true when the subscription expired: forget it."""

    code = "push"

    def __init__(self, message: str, *, gone: bool = False) -> None:
        super().__init__(message)
        self.gone = gone


def _crypto() -> Any:
    try:
        from cryptography.hazmat.primitives.asymmetric import ec
    except ImportError:  # pragma: no cover - depends on the environment
        raise ImportError('web push needs the cryptography package: pip install "rational[crypto]"') from None
    return ec


def new_vapid_key() -> str:
    """A new VAPID private key (P-256, base64url), to keep in an environment variable."""
    ec = _crypto()
    number = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    return b64url_encode(number.to_bytes(32, "big"))


def _private_key(text: str) -> Any:
    ec = _crypto()
    try:
        return ec.derive_private_key(int.from_bytes(b64url_decode(text), "big"), ec.SECP256R1())
    except ValueError:
        raise ValueError("not a VAPID private key: make one with rational.webpush.new_vapid_key()") from None


def _public_bytes(key: Any) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    return bytes(key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))


def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:length]


def encrypt(
    payload: bytes, p256dh: str, auth: str, *, sender_key: str | None = None, salt: bytes | None = None
) -> bytes:
    """``payload`` encrypted for one subscription (``aes128gcm``, RFC 8291), with its header.

    ``sender_key`` and ``salt`` are for tests; each message gets a new key pair and salt otherwise.
    """
    ec = _crypto()
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if len(payload) > RECORD_SIZE - 17 - 86:
        raise PushError("a push message carries at most 3993 bytes")
    receiver = b64url_decode(p256dh)
    server = _private_key(sender_key) if sender_key else ec.generate_private_key(ec.SECP256R1())
    try:
        receiver_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), receiver)
    except ValueError:
        raise PushError("the subscription's p256dh key is malformed") from None
    server_public = _public_bytes(server)
    secret = server.exchange(ec.ECDH(), receiver_key)
    ikm = _hkdf(b64url_decode(auth), secret, b"WebPush: info\x00" + receiver + server_public, 32)
    salt = salt if salt is not None else os.urandom(16)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)  # 0x02: the last (and only) record
    header = salt + struct.pack(">IB", RECORD_SIZE, len(server_public)) + server_public
    return header + body


def vapid_authorization(endpoint: str, private_key: str, contact: str, *, ttl: int = 12 * 60 * 60) -> str:
    """The ``Authorization`` header for a request to ``endpoint``'s push service (VAPID, RFC 8292)."""
    key = _private_key(private_key)
    parts = urlsplit(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(time.time()) + ttl, "sub": contact}
    return f"vapid t={es256_jwt(key, claims, typ='JWT')}, k={b64url_encode(_public_bytes(key))}"


class WebPush:
    """Sends push messages, signed with ``private_key`` (see :func:`new_vapid_key`).

    ``contact`` (``"mailto:..."`` or an ``https://`` address) tells push services whom to reach about your
    messages. ``services`` lists the push services' hosts that subscriptions may point at (``*`` matches one
    part or more): the major browsers' by default.
    """

    def __init__(self, *, private_key: str, contact: str, services: Sequence[str] = PUSH_SERVICES) -> None:
        if not contact.startswith(("mailto:", "https://")):
            raise ValueError('contact must be a "mailto:" or "https://" address')
        _private_key(private_key)  # a bad key fails here, not at the first push
        self.private_key = private_key
        self.contact = contact
        self.services = tuple(services)

    @property
    def public_key(self) -> str:
        """The key browsers subscribe with (``applicationServerKey``), base64url."""
        return b64url_encode(_public_bytes(_private_key(self.private_key)))

    def check(self, subscription: Any) -> dict[str, Any]:
        """The subscription the browser sent, if it is well formed and at a known push service.

        Raises:
            PushError: it is not.
        """
        if not isinstance(subscription, dict):
            raise PushError("a subscription is a mapping with endpoint and keys")
        endpoint, keys = subscription.get("endpoint"), subscription.get("keys")
        if not isinstance(endpoint, str) or not isinstance(keys, dict):
            raise PushError("a subscription has an endpoint and keys")
        p256dh, auth = keys.get("p256dh"), keys.get("auth")
        if not isinstance(p256dh, str) or not isinstance(auth, str):
            raise PushError("a subscription's keys are p256dh and auth")
        try:
            sizes = len(b64url_decode(p256dh)), len(b64url_decode(auth))
            parts = urlsplit(endpoint)
        except ValueError:
            raise PushError("a subscription's keys are base64url and its endpoint is a URL") from None
        if sizes != (65, 16):
            raise PushError("a subscription's p256dh key has 65 bytes and its auth secret 16")
        if not endpoint.isascii() or len(endpoint) > MAX_ENDPOINT:
            raise PushError(f"a subscription's endpoint is ASCII, of at most {MAX_ENDPOINT} characters")
        host = parts.hostname or ""
        if parts.scheme != "https" or not any(fnmatch.fnmatchcase(host, pattern) for pattern in self.services):
            raise PushError(f"{host or endpoint!r} is not a known push service")
        return {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}

    async def send(
        self, subscription: dict[str, Any], message: dict[str, Any], *, ttl: int = 24 * 60 * 60, urgency: str = "normal"
    ) -> None:
        """Send ``message`` (JSON: ``title``, ``body``, ``url``, ``tag``) to one subscription. ``ttl`` is how
        long the push service keeps it for a device that is off; ``urgency`` is ``"very-low"`` to ``"high"``.

        Raises:
            PushError: the subscription is not acceptable, or the service refused (``gone`` if it expired).
        """
        sub = self.check(subscription)
        body = encrypt(json.dumps(message, separators=(",", ":")).encode(), sub["keys"]["p256dh"], sub["keys"]["auth"])
        headers = {
            "Authorization": vapid_authorization(sub["endpoint"], self.private_key, self.contact),
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
            "TTL": str(ttl),
            "Urgency": urgency,
        }
        try:
            await _http.request("POST", sub["endpoint"], content=body, headers=headers)
        except _http.HTTPError as e:
            raise PushError(str(e), gone=e.status in (404, 410)) from None
