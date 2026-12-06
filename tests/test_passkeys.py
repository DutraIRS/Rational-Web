"""Passkeys (WebAuthn): making one and signing in with it, checked against a software authenticator."""

import asyncio
import base64
import contextlib
import hashlib
import json
import os
import random
import struct
import types

import pytest

pytest.importorskip("cryptography")

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa

import rational.security as security_module
from rational import App, Column, Page, State, Text
from rational.passkeys import EDDSA, ES256, RS256, Passkey, PasskeyError, Passkeys, _cbor
from rational.testing import TestClient

ORIGIN = "https://shop.example"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def cbor(value) -> bytes:
    """Just enough of a CBOR encoder for an authenticator's answer."""

    def head(major, n):
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, "big")
        raise ValueError(n)

    if isinstance(value, bool) or value is None:
        return bytes([0xF5 if value is True else 0xF4 if value is False else 0xF6])
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        return head(3, len(value.encode())) + value.encode()
    if isinstance(value, list):
        return head(4, len(value)) + b"".join(map(cbor, value))
    return head(5, len(value)) + b"".join(cbor(k) + cbor(v) for k, v in value.items())


class Authenticator:
    """A phone or a security key, in software: it makes a key pair and signs as WebAuthn says."""

    def __init__(self, alg=ES256, *, origin=ORIGIN, rp_id="shop.example", verified=True):
        self.alg, self.origin, self.rp_id, self.verified = alg, origin, rp_id, verified
        self.key = {
            ES256: lambda: ec.generate_private_key(ec.SECP256R1()),
            EDDSA: ed25519.Ed25519PrivateKey.generate,
            RS256: lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048),
        }[alg]()
        self.credential_id = os.urandom(16)
        self.count = 0
        self.user_handle = None

    def cose(self):
        public = self.key.public_key()
        if self.alg == ES256:
            n = public.public_numbers()
            return {1: 2, 3: ES256, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")}
        if self.alg == EDDSA:
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

            return {1: 1, 3: EDDSA, -1: 6, -2: public.public_bytes(Encoding.Raw, PublicFormat.Raw)}
        n = public.public_numbers()
        return {1: 3, 3: RS256, -1: n.n.to_bytes(256, "big"), -2: n.e.to_bytes(3, "big")}

    def auth_data(self, *, credential=False):
        flags = 0x01 | (0x04 if self.verified else 0) | (0x40 if credential else 0)
        data = hashlib.sha256(self.rp_id.encode()).digest() + bytes([flags]) + struct.pack(">I", self.count)
        if credential:
            data += bytes(16) + struct.pack(">H", len(self.credential_id)) + self.credential_id + cbor(self.cose())
        return data

    def client_data(self, kind, options):
        return json.dumps({"type": kind, "challenge": options["challenge"], "origin": self.origin}).encode()

    def create(self, options):
        self.user_handle = base64.urlsafe_b64decode(options["user"]["id"] + "==")
        attestation = cbor({"fmt": "none", "attStmt": {}, "authData": self.auth_data(credential=True)})
        response = {
            "clientDataJSON": b64(self.client_data("webauthn.create", options)),
            "attestationObject": b64(attestation),
            "transports": ["internal"],
        }
        return {"id": b64(self.credential_id), "type": "public-key", "response": response}

    def get(self, options, *, count_step=1):
        self.count += count_step
        auth, client = self.auth_data(), self.client_data("webauthn.get", options)
        signed = auth + hashlib.sha256(client).digest()
        if self.alg == ES256:
            signature = self.key.sign(signed, ec.ECDSA(hashes.SHA256()))
        elif self.alg == EDDSA:
            signature = self.key.sign(signed)
        else:
            signature = self.key.sign(signed, padding.PKCS1v15(), hashes.SHA256())
        response = {
            "clientDataJSON": b64(client),
            "authenticatorData": b64(auth),
            "signature": b64(signature),
            "userHandle": b64(self.user_handle) if self.user_handle else None,
        }
        return {"id": b64(self.credential_id), "type": "public-key", "response": response}


def options_of(node):
    return json.loads(node.attr("data-rw-passkey"))["options"]


@pytest.fixture
def passkeys():
    return Passkeys(App(title="Shop", secret_key="k" * 32), origin=ORIGIN)


def register(passkeys, device, user_id=42):
    node = passkeys.register_button("Add", user_id=user_id, user_name="ada@example.com", on_passkey=print)
    return asyncio.run(passkeys.verify_registration(device.create(options_of(node)), user_id=user_id))


def sign_in(passkeys, device, key, **options):
    node = passkeys.sign_in_button("Sign in", on_passkey=print)
    return asyncio.run(passkeys.verify_sign_in(device.get(options_of(node), **options), key))


@pytest.mark.parametrize("alg", [ES256, EDDSA, RS256])
def test_a_passkey_is_made_and_then_signs_in(passkeys, alg):
    device = Authenticator(alg)
    key = register(passkeys, device)
    assert key.credential_id == b64(device.credential_id) and key.user_id == 42 and key.transports == ("internal",)
    assert sign_in(passkeys, device, key) == 1
    assert passkeys.credential_id(device.get(options_of(passkeys.sign_in_button("x", on_passkey=print)))) == (
        key.credential_id
    )


def test_the_options_ask_for_a_passkey_that_checks_who_it_is(passkeys):
    node = passkeys.register_button("Add", user_id=7, user_name="ada@example.com", on_passkey=print)
    options = options_of(node)
    assert options["rp"] == {"name": "Shop", "id": "shop.example"}
    assert options["user"] == {"id": b64(b"7"), "name": "ada@example.com", "displayName": "ada@example.com"}
    assert options["authenticatorSelection"] == {"residentKey": "required", "userVerification": "required"}
    assert [p["alg"] for p in options["pubKeyCredParams"]] == [ES256, EDDSA, RS256]
    assert node.tag == "button" and node.attr("type") == "button"
    assert options_of(passkeys.sign_in_button("x", on_passkey=print))["rpId"] == "shop.example"


def test_a_challenge_works_once(passkeys):
    device = Authenticator()
    node = passkeys.register_button("Add", user_id=1, user_name="a", on_passkey=print)
    answer = device.create(options_of(node))
    asyncio.run(passkeys.verify_registration(answer, user_id=1))
    with pytest.raises(PasskeyError, match="already used"):
        asyncio.run(passkeys.verify_registration(answer, user_id=1))


def test_an_old_challenge_is_refused(passkeys, monkeypatch):
    device = Authenticator()
    node = passkeys.register_button("Add", user_id=1, user_name="a", on_passkey=print)
    later = security_module.time.time() + passkeys.challenge_ttl + 1
    monkeypatch.setattr(security_module, "time", types.SimpleNamespace(time=lambda: later))
    with pytest.raises(PasskeyError, match="expired"):
        asyncio.run(passkeys.verify_registration(device.create(options_of(node)), user_id=1))


def test_a_challenge_is_for_one_user_and_one_purpose(passkeys):
    device = Authenticator()
    node = passkeys.register_button("Add", user_id=1, user_name="a", on_passkey=print)
    with pytest.raises(PasskeyError, match="something else"):
        asyncio.run(passkeys.verify_registration(device.create(options_of(node)), user_id=2))
    key = register(passkeys, device)
    registering = passkeys.register_button("Add", user_id=42, user_name="a", on_passkey=print)
    with pytest.raises(PasskeyError, match="something else"):  # a registration challenge cannot sign in
        asyncio.run(passkeys.verify_sign_in(device.get(options_of(registering)), key))


def test_another_site_is_refused(passkeys):
    with pytest.raises(PasskeyError, match="another site"):
        register(passkeys, Authenticator(origin="https://shop.example.evil"))
    with pytest.raises(PasskeyError, match="another site") as caught:
        register(passkeys, Authenticator(rp_id="evil.example"))
    assert caught.value.reason == "other_site" and caught.value.message.key == "rw.passkey.other_site"


def test_the_device_must_check_who_it_is(passkeys):
    with pytest.raises(PasskeyError, match="fingerprint, face or PIN"):
        register(passkeys, Authenticator(verified=False))


def test_a_wrong_signature_or_an_unknown_passkey_is_refused(passkeys):
    device = Authenticator()
    key = register(passkeys, device)
    other = register(passkeys, Authenticator())
    with pytest.raises(PasskeyError, match="not known"):
        sign_in(passkeys, device, None)
    with pytest.raises(PasskeyError, match="not known"):
        sign_in(passkeys, device, other)  # the stored key of another credential
    forged = Passkey(key.credential_id, other.public_key, user_id=42)  # right id, someone else's public key
    with pytest.raises(PasskeyError, match="signature"):
        sign_in(passkeys, device, forged)


def test_a_counter_that_goes_backwards_means_a_copied_key(passkeys):
    device = Authenticator()
    key = register(passkeys, device)
    count = sign_in(passkeys, device, key)
    with pytest.raises(PasskeyError, match="copied"):
        sign_in(passkeys, device, Passkey(key.credential_id, key.public_key, sign_count=count + 5, user_id=42))
    synced = Authenticator()  # synced passkeys always say 0
    synced_key = register(passkeys, synced)
    assert sign_in(passkeys, synced, synced_key, count_step=0) == 0
    assert sign_in(passkeys, synced, synced_key, count_step=0) == 0


def test_a_passkey_of_another_account_is_refused(passkeys):
    device = Authenticator()
    key = register(passkeys, device, user_id=42)
    with pytest.raises(PasskeyError, match="another account"):
        sign_in(passkeys, device, Passkey(key.credential_id, key.public_key, user_id=43))


@pytest.mark.parametrize(
    ("error", "message"),
    [
        ("NotAllowedError", "cancelled or timed out"),
        ("InvalidStateError", "already has a passkey"),
        ("NotSupportedError", "cannot use passkeys"),
        ("SecurityError", "could not be used"),
    ],
)
def test_the_browsers_errors_become_messages(passkeys, error, message):
    with pytest.raises(PasskeyError, match=message):
        asyncio.run(passkeys.verify_registration({"error": error, "message": "..."}, user_id=1))


def test_malformed_answers_are_passkey_errors_and_nothing_else(passkeys):
    malformed = [
        {},
        {"response": {}},
        {"response": {"clientDataJSON": "!!"}},
        {"response": {"clientDataJSON": b64(b"[]")}},
        [],
    ]
    for answer in malformed:
        with pytest.raises(PasskeyError):
            asyncio.run(passkeys.verify_registration(answer, user_id=1))
    rng = random.Random(5)
    for _ in range(2000):
        data = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 40)))
        with contextlib.suppress(PasskeyError):  # anything else escapes and fails the test
            _cbor(data)


def test_the_origin_must_be_a_site_address():
    app = App(secret_key="k" * 32)
    for bad in ("shop.example", "http://shop.example", "https://shop.example/login", "http://127.0.0.1:8000"):
        with pytest.raises(ValueError, match="site's address"):
            Passkeys(app, origin=bad)
    assert Passkeys(app, origin="http://localhost:8000").rp_id == "localhost"
    assert Passkeys(app, origin="https://www.shop.example", rp_id="shop.example").rp_id == "shop.example"
    with pytest.raises(ValueError, match="64 bytes"):
        Passkeys(app, origin=ORIGIN).register_button("x", user_id="u" * 65, user_name="a", on_passkey=print)


def test_the_answer_reaches_the_buttons_handler_as_an_event():
    app = App(secret_key="k" * 32)
    passkeys = Passkeys(app, origin=ORIGIN)
    device = Authenticator()

    @app.page("/account")
    class Account(Page):
        message = State("")

        async def added(self, response: dict):
            try:
                key = await passkeys.verify_registration(response, user_id=42)
            except PasskeyError as e:
                self.message = str(e)
            else:
                self.message = f"added {key.credential_id}"

        def render(self):
            button = passkeys.register_button("Add a passkey", user_id=42, user_name="ada", on_passkey=self.added)
            return Column(button, Text(self.message))

    page = TestClient(app).open("/account")
    (button,) = page.dom.find_all("button")
    answer = device.create(json.loads(button.get("data-rw-passkey"))["options"])
    page.fire(button.get("data-rw-on-passkey"), {"value": answer})
    assert f"added {b64(device.credential_id)}" in page.text
    page.fire(page.dom.find_all("button")[0].get("data-rw-on-passkey"), {"value": {"error": "NotAllowedError"}})
    assert "cancelled" in page.text


def test_an_uncaught_error_reaches_the_visitor_in_their_language():
    from rational.i18n import I18n

    app = App(secret_key="k" * 32, i18n=I18n({"en": {}, "pt": {"rw.passkey.cancelled": "A chave foi cancelada."}}))
    passkeys = Passkeys(app, origin=ORIGIN)

    @app.page("/")
    class Home(Page):
        async def signed_in(self, response: dict):
            await passkeys.verify_sign_in(response, None)  # no try: the framework shows the error

        def render(self):
            return passkeys.sign_in_button("Sign in", on_passkey=self.signed_in)

    client = TestClient(app)
    client.http.cookies.set("rw_lang", "pt")
    page = client.open("/")
    (button,) = page.dom.find_all("button")
    reply = page.fire(button.get("data-rw-on-passkey"), {"value": {"error": "NotAllowedError"}}, check=False)
    assert reply["error"] == {"code": "passkey", "message": "A chave foi cancelada."}
