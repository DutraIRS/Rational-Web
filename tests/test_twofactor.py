"""Two-factor sign-in: authenticator app codes (RFC 6238), recovery codes and the second step of signing in."""

import asyncio
import base64
import re
import types

import pytest
from pydantic import BaseModel

import rational.twofactor as twofactor_module
from rational import App, Column, FieldError, Form, Input, Page, Text
from rational.testing import TestClient
from rational.twofactor import TwoFactor, Verified, hash_recovery_code, new_recovery_codes, new_secret, totp

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()  # RFC 6238, appendix B (SHA-1)
NOW = 1_000_000_000.0


@pytest.fixture
def clock(monkeypatch):
    """The module's clock, set by the test: ``clock.now = ...``."""
    state = types.SimpleNamespace(now=NOW)
    monkeypatch.setattr(twofactor_module, "time", types.SimpleNamespace(time=lambda: state.now))
    return state


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize(
    ("at", "code"),
    [
        (59, "94287082"),
        (1111111109, "07081804"),
        (1111111111, "14050471"),
        (1234567890, "89005924"),
        (2000000000, "69279037"),
        (20000000000, "65353130"),
    ],
)
def test_codes_match_the_rfc_test_vectors(at, code):
    assert totp(RFC_SECRET, at, digits=8) == code


def test_a_new_secret_is_160_random_bits_in_base32():
    secret = new_secret()
    assert len(base64.b32decode(secret)) == 20 and secret != new_secret()
    assert re.fullmatch(r"\d{6}", totp(secret))


def test_codes_from_a_period_before_or_after_are_accepted_and_further_ones_are_not(clock):
    two_factor = TwoFactor(App())
    secret = new_secret()
    for offset, accepted in ((-30, True), (0, True), (30, True), (-60, False), (60, False)):
        code = totp(secret, NOW + offset)
        assert (run(two_factor.verify(code, secret, user_id=offset)) is not None) is accepted, offset


def test_a_code_works_once(clock):
    two_factor = TwoFactor(App())
    secret = new_secret()
    code = totp(secret, NOW)
    assert run(two_factor.verify(code, secret, user_id=7)) == Verified(7)
    assert run(two_factor.verify(code, secret, user_id=7)) is None  # seen over a shoulder, too late
    assert run(two_factor.verify(code, secret, user_id=8)) is not None  # someone else's code is theirs


def test_spaces_in_a_typed_code_are_fine_and_wrong_codes_are_refused(clock):
    two_factor = TwoFactor(App())
    secret = new_secret()
    code = totp(secret, NOW)
    assert run(two_factor.verify(f" {code[:3]} {code[3:]} ", secret, user_id=1)) is not None
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    assert run(two_factor.verify(wrong, secret, user_id=2)) is None
    assert run(two_factor.verify("12345", secret, user_id=2)) is None
    with pytest.raises(ValueError, match="not base32"):
        run(two_factor.verify("123456", "not base32!", user_id=2))


def test_recovery_codes_are_random_and_stored_as_hashes():
    codes = new_recovery_codes()
    assert len(codes) == 10 and len(set(codes)) == 10
    assert all(re.fullmatch(r"[a-z2-9]{5}-[a-z2-9]{5}-[a-z2-9]{5}", c) for c in codes)
    assert not set("01ilo") & set("".join(codes))  # nothing to misread
    assert hash_recovery_code(codes[0]) == hash_recovery_code(codes[0].upper().replace("-", " "))


def test_a_recovery_code_signs_in_once_and_says_which_hash_to_remove(clock):
    two_factor = TwoFactor(App())
    codes = new_recovery_codes(3)
    stored = [hash_recovery_code(c) for c in codes]
    assert run(two_factor.verify(codes[1], new_secret(), user_id=1, recovery=stored)) == Verified(1, stored[1])
    assert run(two_factor.verify(codes[1], new_secret(), user_id=1, recovery=stored)) is None
    assert run(two_factor.verify("aaaaa-bbbbb-ccccc", new_secret(), user_id=1, recovery=stored)) is None


def test_the_setup_address_and_its_qr_code():
    two_factor = TwoFactor(App(title="Shop & Co"))
    uri = two_factor.setup_uri("JBSWY3DPEHPK3PXP", "ada@example.com")
    assert uri == (
        "otpauth://totp/Shop%20%26%20Co:ada@example.com?secret=JBSWY3DPEHPK3PXP&issuer=Shop+%26+Co&digits=6&period=30"
    )
    svg = two_factor.qr_code("JBSWY3DPEHPK3PXP", "ada@example.com", label="Scan me").html
    assert svg.startswith('<svg role="img" aria-label="Scan me" ') and "<path" in svg


# -- the second step, in an app ------------------------------------------------------------------------------

SECRETS = {"ada": new_secret(), "bob": None}  # bob has no second step
RECOVERY: dict[str, list[str]] = {}


class PasswordForm(BaseModel):
    name: str


class CodeForm(BaseModel):
    code: str


TWO_FACTOR: list[TwoFactor] = []  # the current app's, set by make_app


class Login(Page):
    async def sign_in(self, form: PasswordForm):  # the password check is left out
        if SECRETS.get(form.name):
            TWO_FACTOR[0].begin(self.context.session, form.name)
            self.navigate("/login/code")
        else:
            self.context.session.login(form.name)
            self.navigate("/account")

    def render(self):
        return Form(Input("Name", name="name"), on_submit=self.sign_in)


class Code(Page):
    def mount(self):
        if TWO_FACTOR[0].pending(self.context.session) is None:
            self.navigate("/login")

    async def check(self, form: CodeForm):
        two_factor, session = TWO_FACTOR[0], self.context.session
        user = two_factor.pending(session)
        if user is None:
            self.navigate("/login")
            return
        result = await two_factor.complete(session, form.code, SECRETS[user], recovery=RECOVERY.get(user, []))
        if result is None:
            raise FieldError("code", "Wrong code")
        if result.recovery_code:
            RECOVERY[user].remove(result.recovery_code)
        self.navigate("/account")

    def render(self):
        return Form(Input("Code", name="code"), on_submit=self.check)


class Account(Page):
    def render(self):
        return Column(Text(f"Hello, {self.context.session.user}"))


def make_app():
    app = App(login_path="/login")
    TWO_FACTOR[:] = [TwoFactor(app, issuer="Test")]
    app.page("/login")(Login)
    app.page("/login/code")(Code)
    app.page("/account", auth="required")(Account)
    return app


def sign_in(client, name):
    return client.open("/login").submit({"name": name})


def test_after_the_password_a_code_is_needed_before_the_user_is_signed_in(clock):
    with TestClient(make_app()) as client:
        assert sign_in(client, "ada")["actions"] == [{"op": "navigate", "url": "/login/code"}]
        assert client.http.get("/account", headers={"accept": "text/html"}, follow_redirects=False).status_code == 303
        page = client.open("/login/code")
        wrong = page.submit({"code": "000000" if totp(SECRETS["ada"], NOW) != "000000" else "111111"}, check=False)
        assert wrong["error"]["details"] == [{"field": "code", "message": "Wrong code"}]
        assert page.submit({"code": totp(SECRETS["ada"], NOW)})["actions"] == [{"op": "navigate", "url": "/account"}]
        assert "Hello, ada" in client.open("/account").text


def test_without_a_second_step_the_password_is_enough(clock):
    with TestClient(make_app()) as client:
        assert sign_in(client, "bob")["actions"] == [{"op": "navigate", "url": "/account"}]
        assert "Hello, bob" in client.open("/account").text


def test_too_many_wrong_codes_or_too_long_mean_signing_in_again(clock):
    with TestClient(make_app()) as client:
        sign_in(client, "ada")
        page = client.open("/login/code")
        good = totp(SECRETS["ada"], NOW)
        bad = f"{(int(good) + 500_000) % 1_000_000:06d}"
        for _ in range(5):
            page.submit({"code": bad}, check=False)
        # the right code is now too late: the password must be given again
        assert page.submit({"code": good})["actions"] == [{"op": "navigate", "url": "/login"}]

        sign_in(client, "ada")
        page = client.open("/login/code")
        clock.now = NOW + 5 * 60 + 1
        late = page.submit({"code": totp(SECRETS["ada"], clock.now)})
        assert late["actions"] == [{"op": "navigate", "url": "/login"}]


def test_a_recovery_code_signs_in_and_is_used_up(clock):
    RECOVERY["ada"] = [hash_recovery_code("abcde-fghjk-mnpqr")]
    with TestClient(make_app()) as client:
        sign_in(client, "ada")
        page = client.open("/login/code")
        assert page.submit({"code": "ABCDE FGHJK MNPQR"})["actions"] == [{"op": "navigate", "url": "/account"}]
        assert RECOVERY["ada"] == []


def test_cancel_forgets_the_half_signed_in_user():
    from rational.session import Session

    two_factor = TwoFactor(App())
    session = Session("id")
    two_factor.begin(session, 3)
    assert two_factor.pending(session) == 3
    two_factor.cancel(session)
    assert two_factor.pending(session) is None and session.user is None
