"""Sign-in with OAuth 2 / OpenID Connect providers, against a fake provider."""

import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from rational import App, Forbidden, Page, Text, _http
from rational.oauth import OAuth, apple, github, google, microsoft, oidc
from rational.testing import TestClient


class FakeProvider:
    """Answers discovery, token and profile requests like Google (and GitHub's API)."""

    def __init__(self):
        self.challenge = None
        self.token_forms = []
        self.fail_token = False

    async def __call__(self, method, url, *, form=None, headers=None, **kwargs):
        if url.endswith("/.well-known/openid-configuration"):
            return {
                "issuer": url.removesuffix("/.well-known/openid-configuration"),
                "authorization_endpoint": "https://idp.example/authorize",
                "token_endpoint": "https://idp.example/token",
                "userinfo_endpoint": "https://idp.example/userinfo",
            }
        if url in ("https://idp.example/token", "https://github.com/login/oauth/access_token") or "token" in url:
            self.token_forms.append(form)
            if self.fail_token:
                raise _http.HTTPError(400, "invalid_grant", url)
            return {"access_token": "at-123", "token_type": "Bearer"}
        assert headers["Authorization"] == "Bearer at-123"
        if url == "https://api.github.com/user":
            return {"id": 42, "login": "ada", "name": None, "avatar_url": "https://avatars.example/ada"}
        if url == "https://api.github.com/user/emails":
            return [
                {"email": "old@x.example", "primary": False, "verified": True},
                {"email": "ada@x.example", "primary": True, "verified": True},
            ]
        return {"sub": "g-1", "email": "ada@x.example", "email_verified": True, "name": "Ada", "picture": None}


def oauth_app(provider, on_login=None):
    app = App(secret_key="k" * 40)
    signed_in = []

    async def default_login(context, person):
        signed_in.append(person)
        return {"id": person.id, "email": person.email}

    oauth = OAuth(app, base_url="https://shop.example/", on_login=on_login or default_login)
    oauth.add(provider)

    @app.page("/orders", auth="required")
    class Orders(Page):
        def render(self):
            return Text(f"Orders of {self.context.user['email']}")

    return app, oauth, signed_in


def start(client, url):
    response = client.http.get(url, follow_redirects=False)
    assert response.status_code == 303
    location = urlsplit(response.headers["location"])
    return location, {k: v[0] for k, v in parse_qs(location.query).items()}


def callback(client, provider, **params):
    return client.http.get(f"/auth/{provider}/callback", params=params, follow_redirects=False)


@pytest.fixture
def fake(monkeypatch):
    provider = FakeProvider()
    monkeypatch.setattr(_http, "request", provider)
    return provider


def test_signing_in_with_an_openid_provider(fake):
    app, oauth, signed_in = oauth_app(google(client_id="cid", client_secret="secret"))
    client = TestClient(app)
    assert oauth.login_url("google", next="/orders") == "/auth/google/login?next=%2Forders"
    location, params = start(client, oauth.login_url("google", next="/orders"))
    assert location.netloc == "idp.example" and location.path == "/authorize"
    assert params["redirect_uri"] == "https://shop.example/auth/google/callback"
    assert params["scope"] == "openid email profile" and params["code_challenge_method"] == "S256"
    assert params["client_id"] == "cid" and params["state"] and params["nonce"]

    done = callback(client, "google", code="the-code", state=params["state"])
    assert done.status_code == 303 and done.headers["location"] == "/orders"
    form = fake.token_forms[0]
    assert form["code"] == "the-code" and form["client_secret"] == "secret"
    digest = hashlib.sha256(form["code_verifier"].encode()).digest()
    assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == params["code_challenge"]  # PKCE holds
    assert signed_in[0].email == "ada@x.example" and signed_in[0].email_verified and signed_in[0].id == "g-1"
    assert "Orders of ada@x.example" in client.http.get("/orders").text

    again = callback(client, "google", code="the-code", state=params["state"])
    assert again.status_code == 400  # the state is used up


def test_forged_cancelled_and_refused_sign_ins(fake):
    app, _oauth, _ = oauth_app(google(client_id="cid", client_secret="s"), on_login=lambda ctx, person: None)
    client = TestClient(app)
    assert callback(client, "google", code="c", state="x").status_code == 400  # no sign-in started here

    _, params = start(client, "/auth/google/login")
    assert callback(client, "google", code="c", state="forged").status_code == 400
    _, params = start(client, "/auth/google/login")
    cancelled = callback(client, "google", error="access_denied", state=params["state"])
    assert cancelled.status_code == 400 and "cancelled" in cancelled.text
    _, params = start(client, "/auth/google/login")
    refused = callback(client, "google", code="c", state=params["state"])
    assert refused.status_code == 403 and "cannot sign in" in refused.text
    _, params = start(client, "/auth/google/login")
    assert callback(client, "github", code="c", state=params["state"]).status_code == 400  # another provider
    assert client.http.get("/auth/nope/login", follow_redirects=False).status_code == 404


def test_next_must_stay_on_the_site_and_provider_errors_are_reported(fake):
    app, _, _ = oauth_app(google(client_id="cid", client_secret="s"))
    client = TestClient(app)
    _, params = start(client, "/auth/google/login?next=https://evil.example/")
    assert callback(client, "google", code="c", state=params["state"]).headers["location"] == "/"

    fake.fail_token = True
    _, params = start(client, "/auth/google/login")
    failed = callback(client, "google", code="c", state=params["state"])
    assert failed.status_code == 502 and "Could not sign in with google" in failed.text


def test_github_uses_its_api_for_the_verified_primary_email(fake):
    app, _, signed_in = oauth_app(github(client_id="gh", client_secret="s"))
    client = TestClient(app)
    location, params = start(client, "/auth/github/login")
    assert location.netloc == "github.com" and params["scope"] == "read:user user:email"
    callback(client, "github", code="c", state=params["state"])
    person = signed_in[0]
    assert (person.id, person.email, person.email_verified, person.name) == ("42", "ada@x.example", True, "ada")


def test_microsoft_and_custom_providers_are_configured_without_discovery_calls(fake):
    provider = microsoft(client_id="ms", client_secret="s", tenant="organizations")
    assert provider.authorize_url == "https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize"
    custom = oidc("okta", "https://dev.okta.example", client_id="o", client_secret="s", scopes=("groups",))
    assert custom.scopes == ("openid", "email", "profile", "groups") and custom.authorize_url == ""


def _make_apple_key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return key, pem


def _id_token(payload: dict) -> str:
    import base64 as _b64
    import json as _json

    def enc(d):
        return _b64.urlsafe_b64encode(_json.dumps(d).encode()).rstrip(b"=").decode()

    return enc({"alg": "RS256", "kid": "ak"}) + "." + enc(payload) + "."


def test_apple_sign_in_works_from_a_cross_site_form_post(monkeypatch):
    import base64 as _b64
    import json as _json

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    import rational.oauth as oauth_module
    from rational.oauth import apple

    key, pem = _make_apple_key()
    claims = {"iss": "https://appleid.apple.com", "aud": "com.example.web", "sub": "a-1", "email": "ada@icloud.com"}
    claims |= {"email_verified": "true", "exp": time.time() + 600}  # Apple sends "true" as text
    seen = {}

    async def apple_fake(method, url, *, form=None, **kwargs):
        seen["form"] = form
        assert url == "https://appleid.apple.com/auth/token"
        return {"access_token": "at", "id_token": _id_token({**claims, "nonce": seen["nonce"]})}

    monkeypatch.setattr(oauth_module._http, "request", apple_fake)
    provider = apple(client_id="com.example.web", team_id="TEAM123", key_id="KEY1", private_key=pem)
    app, _, signed_in = oauth_app(provider)
    client = TestClient(app)
    client.http.base_url = "https://shop.example"  # the flow cookie is Secure, as Apple requires HTTPS

    location, params = start(client, "/auth/apple/login")
    seen["nonce"] = params["nonce"]
    assert location.netloc == "appleid.apple.com" and params["response_mode"] == "form_post"
    assert "code_challenge" not in params and params["scope"] == "openid name email"
    flow_cookie = next(c for c in client.http.cookies.jar if c.name == "rw_oauth")
    assert flow_cookie.secure and flow_cookie.path == "/auth"

    client.http.cookies.clear()  # a cross-site POST carries no SameSite=Lax cookie: only the flow's
    client.http.cookies.set("rw_oauth", flow_cookie.value, domain=flow_cookie.domain, path="/auth")
    form = {"code": "the-code", "state": params["state"], "user": '{"name": {"firstName": "Ada", "lastName": "L"}}'}
    done = client.http.post("/auth/apple/callback", data=form, follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"] == "/"
    person = signed_in[0]
    assert (person.id, person.email, person.email_verified, person.name) == ("a-1", "ada@icloud.com", True, "Ada L")

    secret = seen["form"]["client_secret"]
    assert "code_verifier" not in seen["form"]

    def pad(s):
        return _b64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

    header_b64, payload_b64, signature_b64 = secret.split(".")
    assert _json.loads(pad(header_b64)) == {"alg": "ES256", "kid": "KEY1"}
    payload = _json.loads(pad(payload_b64))
    assert payload["iss"] == "TEAM123" and payload["sub"] == "com.example.web" and payload["exp"] > payload["iat"]
    raw = pad(signature_b64)
    assert len(raw) == 64  # JWT form: r || s
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    key.public_key().verify(der, f"{header_b64}.{payload_b64}".encode(), ec.ECDSA(hashes.SHA256()))

    replayed = client.http.post("/auth/apple/callback", data=form, follow_redirects=False)
    assert replayed.status_code == 400  # the flow cookie was cleared: a second use finds nothing


def test_apple_id_tokens_must_match_this_sign_in(monkeypatch):
    import rational.oauth as oauth_module
    from rational.oauth import apple

    _, pem = _make_apple_key()
    good = {"iss": "https://appleid.apple.com", "aud": "com.example.web", "sub": "a-1", "exp": time.time() + 600}
    for wrong in ({"aud": "com.other.app"}, {"iss": "https://evil.example"}, {"nonce": "another"}, {"exp": 1}):
        answer = {}

        async def apple_fake(method, url, answer=answer, wrong=wrong, **kwargs):
            return {"access_token": "at", "id_token": _id_token({**good, "nonce": answer["nonce"], **wrong})}

        monkeypatch.setattr(oauth_module._http, "request", apple_fake)
        app, _, signed_in = oauth_app(apple(client_id="com.example.web", team_id="T", key_id="K", private_key=pem))
        client = TestClient(app)
        client.http.base_url = "https://shop.example"
        _, params = start(client, "/auth/apple/login")
        answer["nonce"] = params["nonce"]
        failed = client.http.post(
            "/auth/apple/callback", data={"code": "c", "state": params["state"]}, follow_redirects=False
        )
        assert failed.status_code == 502 and not signed_in, wrong


def test_apple_without_cryptography_reports_a_helpful_error(monkeypatch):
    import builtins

    from rational.oauth import apple

    _key, pem = _make_apple_key()
    provider = apple(client_id="c", team_id="t", key_id="k", private_key=pem)
    real_import = builtins.__import__

    def no_crypto(name, *args, **kwargs):
        if name.startswith("cryptography"):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_crypto)
    with pytest.raises(ImportError, match="rational\\[crypto\\]"):
        provider.secret()


def test_a_provider_that_cannot_be_reached_shows_an_error_page(monkeypatch):
    async def unreachable(*args, **kwargs):
        raise _http.HTTPError(0, "timed out", "https://idp.example")

    monkeypatch.setattr(_http, "request", unreachable)
    provider = google(client_id="id", client_secret="secret")
    app, oauth, _signed_in = oauth_app(provider)
    reply = TestClient(app).http.get(oauth.login_url("google"), follow_redirects=False)
    assert reply.status_code == 502 and "Could not sign in" in reply.text


def test_a_half_answered_discovery_changes_nothing(monkeypatch):
    async def partial(*args, **kwargs):
        return {"authorization_endpoint": "https://idp.example/authorize"}

    monkeypatch.setattr(_http, "request", partial)
    provider = google(client_id="id", client_secret="secret")
    app, oauth, _signed_in = oauth_app(provider)
    assert TestClient(app).http.get(oauth.login_url("google"), follow_redirects=False).status_code == 502
    assert provider.authorize_url == ""  # so the next sign-in asks again


def test_only_providers_that_answer_with_a_form_post_accept_one(fake):
    app, oauth, _signed_in = oauth_app(google(client_id="id", client_secret="secret"))
    client = TestClient(app)
    _location, params = start(client, oauth.login_url("google"))
    reply = client.http.post(
        "/auth/google/callback", data={"state": params["state"], "code": "c"}, follow_redirects=False
    )
    assert reply.status_code == 405


def test_a_forged_state_with_non_ascii_characters_is_refused_not_a_crash(fake):
    app, oauth, signed_in = oauth_app(google(client_id="id", client_secret="secret"))
    client = TestClient(app)
    start(client, oauth.login_url("google"))
    assert callback(client, "google", state="é", code="c").status_code == 400 and signed_in == []


@pytest.mark.parametrize("answer", [None, [], "text", {"no": "sub"}])
def test_nonsense_from_the_profile_endpoint_shows_an_error_page(monkeypatch, fake, answer):
    async def replies(method, url, **kwargs):
        return answer if "userinfo" in url else await fake(method, url, **kwargs)

    monkeypatch.setattr(_http, "request", replies)
    app, oauth, _signed_in = oauth_app(google(client_id="id", client_secret="secret"))
    client = TestClient(app)
    _location, params = start(client, oauth.login_url("google"))
    assert callback(client, "google", state=params["state"], code="c").status_code == 502


def test_on_login_can_refuse_with_its_own_message(fake):
    async def refuse(context, person):
        raise Forbidden("This account is suspended")

    app, oauth, _signed_in = oauth_app(google(client_id="id", client_secret="secret"), on_login=refuse)
    client = TestClient(app)
    _location, params = start(client, oauth.login_url("google"))
    reply = callback(client, "google", state=params["state"], code="c")
    assert reply.status_code == 403 and "suspended" in reply.text


def test_client_secrets_stay_out_of_logs():
    assert "s3cret" not in repr(google(client_id="id", client_secret="s3cret"))


def test_apple_needs_an_elliptic_curve_key():
    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    pem = (
        ed25519.Ed25519PrivateKey.generate()
        .private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        .decode()
    )
    with pytest.raises(TypeError, match="EC P-256"):
        apple(client_id="id", team_id="t", key_id="k", private_key=pem).secret()


def test_apples_settings_and_a_name_that_is_not_a_name():
    provider = apple(client_id="id", team_id="t", key_id="k", private_key="pem")
    assert provider.pkce is False and provider.response_mode == "form_post"
    assert provider.secret_lifetime <= 600  # a new one is made for every token request
    claims = {"iss": "https://appleid.apple.com", "aud": "id", "nonce": "n", "exp": time.time() + 60, "sub": "a"}
    token = "x." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".y"
    for form_user in ("[1, 2]", '{"name": "Ada"}', '{"name": {"firstName": 1}}', "not json"):
        assert provider.from_id_token(token, nonce="n", form_user=form_user).name is None
    assert provider.from_id_token(token, nonce="n", form_user='{"name": {"firstName": "Ada"}}').name == "Ada"
    with pytest.raises(ValueError, match="malformed"):
        provider.from_id_token("x." + base64.urlsafe_b64encode(b"[1]").decode().rstrip("=") + ".y", nonce="n")


def test_a_discovery_document_must_name_the_configured_issuer(monkeypatch):
    async def impostor(method, url, **kwargs):
        return {
            "issuer": "https://evil.example",
            "authorization_endpoint": "https://evil.example/authorize",
            "token_endpoint": "https://evil.example/token",
            "userinfo_endpoint": "https://evil.example/userinfo",
        }

    monkeypatch.setattr(_http, "request", impostor)
    app = App(secret_key="k" * 40)
    oauth = OAuth(app, base_url="https://shop.example", on_login=lambda context, person: person.id)
    oauth.add(oidc("idp", "https://idp.example", client_id="c", client_secret="s"))
    reply = TestClient(app).http.get("/auth/idp/login", follow_redirects=False)
    assert reply.status_code == 502 and "evil.example" not in reply.headers.get("location", "")


def test_a_provider_decides_how_to_learn_who_signed_in(fake):
    from rational.oauth import OAuthUser, Provider

    class TokenOnly(Provider):
        """Names the person in the token answer itself, like Apple's ID token: no userinfo call."""

        async def identify(self, tokens, *, nonce, form_user=None):
            assert nonce  # the sign-in's own nonce, for checking an ID token
            return OAuthUser(self.name, "t-7", "t@x.example", True, None, None, raw=tokens)

    provider = TokenOnly(
        "tokenonly",
        "cid",
        "secret",
        ("openid",),
        authorize_url="https://idp.example/authorize",
        token_url="https://idp.example/token",
    )
    app, oauth, signed_in = oauth_app(provider)
    client = TestClient(app)
    _, params = start(client, oauth.login_url("tokenonly"))
    assert callback(client, "tokenonly", code="c", state=params["state"]).status_code == 303
    assert signed_in[0].id == "t-7"


async def test_apple_names_the_person_only_through_the_id_token():
    provider = apple(client_id="cid", team_id="T", key_id="K", private_key="unused")
    with pytest.raises(NotImplementedError, match="ID token"):
        await provider.user("access-token")
