"""Web push: payload encryption (RFC 8291), VAPID signatures (RFC 8292) and the checks before sending."""

import asyncio
import base64
import hashlib
import hmac
import json
import time

import pytest

pytest.importorskip("cryptography")

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import rational.webpush as webpush_module
from rational._http import HTTPError
from rational.webpush import PushError, WebPush, encrypt, new_vapid_key, vapid_authorization

# RFC 8291, section 5 and appendix A
RECEIVER_PUBLIC = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
RECEIVER_PRIVATE = "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"
SENDER_PRIVATE = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"
SALT = "DGv6ra1nlYgDCS1FRnbzlw"
BODY = (
    "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3j"
    "l7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
)
FCM = "https://fcm.googleapis.com/fcm/send/abc123"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def decrypt(body: bytes, receiver_private: str, auth: str) -> bytes:
    """What the browser does with a push message (RFC 8291, the receiver's side)."""
    salt, key_length = body[:16], body[20]
    sender_public, ciphertext = body[21 : 21 + key_length], body[21 + key_length :]
    private = ec.derive_private_key(int.from_bytes(unb64(receiver_private), "big"), ec.SECP256R1())
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    receiver_public = private.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    secret = private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender_public))

    def hkdf(salt, ikm, info, length):
        prk = hmac.new(salt, ikm, hashlib.sha256).digest()
        return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:length]

    ikm = hkdf(unb64(auth), secret, b"WebPush: info\x00" + receiver_public + sender_public, 32)
    cek = hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    plain = AESGCM(cek).decrypt(nonce, ciphertext, None)
    assert plain.endswith(b"\x02")
    return plain[:-1]


def subscription(endpoint=FCM):
    return {"endpoint": endpoint, "keys": {"p256dh": RECEIVER_PUBLIC, "auth": AUTH}}


def test_encryption_matches_the_rfc_example():
    body = encrypt(
        b"When I grow up, I want to be a watermelon", RECEIVER_PUBLIC, AUTH, sender_key=SENDER_PRIVATE, salt=unb64(SALT)
    )
    assert b64(body) == BODY


def test_each_message_gets_a_new_key_and_salt_and_the_browser_can_read_it():
    one, two = (encrypt(b'{"title":"Hi"}', RECEIVER_PUBLIC, AUTH) for _ in range(2))
    assert one[:16] != two[:16] and one[21:86] != two[21:86]
    assert decrypt(one, RECEIVER_PRIVATE, AUTH) == b'{"title":"Hi"}'


def test_a_message_too_large_for_one_record_is_refused():
    with pytest.raises(PushError, match="3993 bytes"):
        encrypt(b"x" * 4000, RECEIVER_PUBLIC, AUTH)
    with pytest.raises(PushError, match="p256dh"):
        encrypt(b"x", b64(b"\x04" + bytes(64)), AUTH)


def test_the_vapid_header_is_a_signed_token_for_the_push_service():
    key = new_vapid_key()
    header = vapid_authorization(FCM, key, "mailto:admin@shop.example")
    token, public = header.removeprefix("vapid t=").split(", k=")
    head, claims, signature = token.split(".")
    assert json.loads(unb64(head)) == {"typ": "JWT", "alg": "ES256"}
    body = json.loads(unb64(claims))
    assert body["aud"] == "https://fcm.googleapis.com" and body["sub"] == "mailto:admin@shop.example"
    assert time.time() < body["exp"] <= time.time() + 24 * 60 * 60  # push services refuse more than a day
    raw = unb64(signature)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    verifier = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(public))
    verifier.verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))  # raises if wrong
    assert public == WebPush(private_key=key, contact="mailto:a@b.example").public_key


def test_only_subscriptions_at_known_push_services_are_accepted():
    push = WebPush(private_key=new_vapid_key(), contact="mailto:a@b.example")
    for endpoint in (FCM, "https://wns2-par02p.notify.windows.com/w/?token=x", "https://web.push.apple.com/abc"):
        assert push.check(subscription(endpoint))["endpoint"] == endpoint
    for endpoint in (
        "http://fcm.googleapis.com/fcm/send/x",  # not https
        "https://169.254.169.254/latest/meta-data",  # the server's own network
        "https://notify.windows.com.evil.example/x",
        "https://evil.example/fcm.googleapis.com",
    ):
        with pytest.raises(PushError, match="not a known push service"):
            push.check(subscription(endpoint))
    for bad in (None, [], {"endpoint": FCM}, {"endpoint": FCM, "keys": {"p256dh": 1}}):
        with pytest.raises(PushError):
            push.check(bad)
    extra = {**subscription(), "expirationTime": None, "evil": "x"}
    assert push.check(extra) == subscription()  # only what is needed is kept


def test_sending_posts_the_encrypted_message_and_reports_expired_subscriptions(monkeypatch):
    sent = []

    async def fake_request(method, url, *, content=None, headers=None, **_):
        sent.append((method, url, content, headers))
        if "gone" in url:
            raise HTTPError(410, "Gone", url)
        if "broken" in url:
            raise HTTPError(500, "Oops", url)

    monkeypatch.setattr(webpush_module._http, "request", fake_request)
    push = WebPush(private_key=new_vapid_key(), contact="mailto:a@b.example")
    asyncio.run(push.send(subscription(), {"title": "Shipped", "url": "/orders/1"}, ttl=60))
    method, url, content, headers = sent[0]
    assert method == "POST" and url == FCM
    assert headers["Content-Encoding"] == "aes128gcm" and headers["TTL"] == "60" and headers["Urgency"] == "normal"
    assert headers["Authorization"].startswith("vapid t=")
    assert json.loads(decrypt(content, RECEIVER_PRIVATE, AUTH)) == {"title": "Shipped", "url": "/orders/1"}
    with pytest.raises(PushError) as gone:
        asyncio.run(push.send(subscription(FCM + "/gone"), {"title": "x"}))
    assert gone.value.gone
    with pytest.raises(PushError) as broken:
        asyncio.run(push.send(subscription(FCM + "/broken"), {"title": "x"}))
    assert not broken.value.gone


def test_keys_and_contact_are_checked_at_once():
    with pytest.raises(ValueError, match="not a VAPID private key"):
        WebPush(private_key=b64(bytes(32)), contact="mailto:a@b.example")
    with pytest.raises(ValueError, match="contact"):
        WebPush(private_key=new_vapid_key(), contact="admin@shop.example")
