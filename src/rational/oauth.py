"""Sign-in with Google, GitHub, Microsoft or any OpenID Connect provider.

::

    async def on_login(context, person):            # person: an OAuthUser
        user = await user_linked_to(person.provider, person.id)
        return user.id if user else None             # None refuses the sign-in

    oauth = OAuth(app, base_url="https://shop.example", on_login=on_login)
    oauth.add(google(client_id=..., client_secret=...))
    oauth.add(github(client_id=..., client_secret=...))

    ButtonLink("Sign in with Google", href=oauth.login_url("google", next="/orders"))

``/auth/<provider>/login`` sends the browser to the provider; ``/auth/<provider>/callback`` (the
redirect URI to register with the provider) checks the answer, asks the provider's server who the
person is, calls ``on_login`` and signs the returned principal in with ``session.login``.

The request carries a one-time ``state``, bound to this browser by a short-lived cookie (against
cross-site request forgery), and a PKCE challenge, so an intercepted code cannot be exchanged by
anyone else. The identity is read from the provider's userinfo endpoint over HTTPS rather than from
a token the browser could have touched. Apple, which has no such endpoint, returns an ID token
straight from its token endpoint; its issuer, audience, expiry and ``nonce`` are checked. For the
others the ``nonce`` is sent but plays no part, since no ID token is read. A provider found by
discovery (:func:`google`, :func:`oidc`) must name the configured issuer in its discovery document.

Match people by ``person.provider`` and ``person.id``. Email addresses can change hands: link an existing
account by its address only if ``person.email_verified`` is true (Microsoft does not report it, so it is false
there) *and* that account's own address was confirmed, or whoever signed up with it first shares the account.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlencode

from fastapi import Request, Response
from fastapi.responses import RedirectResponse

from . import _http
from .bots import TooManyRequests, parse_rate
from .concurrency import maybe_await
from .context import Context
from .errors import RationalError, Redirect
from .http import base_path, local_path, redirect_response
from .messages import Message
from .security import InvalidToken, b64url_decode, b64url_encode, es256_jwt, same_text

if TYPE_CHECKING:
    from .app import App

log = logging.getLogger("rational.oauth")

_FLOW_COOKIE = "rw_oauth"
_FLOW_TTL = 10 * 60.0  # seconds to complete a sign-in at the provider


@dataclass(frozen=True)
class OAuthUser:
    """Who signed in, as the provider describes them."""

    provider: str
    id: str  # stable for this person at this provider (OpenID "sub")
    email: str | None
    email_verified: bool
    name: str | None
    picture: str | None
    raw: dict[str, Any] = field(repr=False)


@dataclass
class Provider:
    """An OAuth 2 / OpenID Connect provider. Use :func:`google`, :func:`github`, :func:`microsoft` or :func:`oidc`."""

    name: str
    client_id: str
    client_secret: str = field(repr=False)
    scopes: tuple[str, ...]
    authorize_url: str = ""
    token_url: str = ""
    userinfo_url: str = ""
    issuer: str | None = None  # OpenID Connect: endpoints are discovered from the issuer
    extra_params: dict[str, str] = field(default_factory=dict)
    pkce: bool = True
    response_mode: str = ""

    def secret(self) -> str:
        """The client secret for a token request. Apple signs a fresh JWT for each one."""
        return self.client_secret

    async def endpoints(self) -> None:
        """Fill in the endpoints from the issuer's discovery document, once."""
        if self.authorize_url or self.issuer is None:
            return
        issuer = self.issuer.rstrip("/")
        config = await _http.request("GET", f"{issuer}/.well-known/openid-configuration")
        if str(config.get("issuer", "")).rstrip("/") != issuer:  # OpenID Connect Discovery 1.0, section 4.3
            raise ValueError(f"the discovery document at {issuer} names another issuer: {config.get('issuer')!r}")
        endpoints = config["authorization_endpoint"], config["token_endpoint"], config["userinfo_endpoint"]
        self.authorize_url, self.token_url, self.userinfo_url = endpoints  # all of them, or none

    async def identify(self, tokens: dict[str, Any], *, nonce: str, form_user: str | None = None) -> OAuthUser:
        """Who signed in, from the token endpoint's answer: here, by asking the userinfo endpoint.

        ``nonce`` is the one this sign-in sent; ``form_user`` is what the provider posted back about the
        person, if anything (Apple sends the name that way, once).
        """
        return await self.user(tokens["access_token"])

    async def user(self, access_token: str) -> OAuthUser:
        """The person behind ``access_token``, from the provider's userinfo endpoint."""
        info = await _http.request("GET", self.userinfo_url, headers={"Authorization": f"Bearer {access_token}"})
        return OAuthUser(
            provider=self.name,
            id=str(info["sub"]),
            email=info.get("email"),
            email_verified=info.get("email_verified") is True,
            name=info.get("name"),
            picture=info.get("picture"),
            raw=info,
        )


class GitHub(Provider):
    """GitHub is OAuth 2 without OpenID Connect: the profile and verified emails come from its API."""

    async def user(self, access_token: str) -> OAuthUser:
        """The GitHub user for ``access_token``. Its email is the primary verified one, or ``None``."""
        headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/vnd.github+json"}
        info = await _http.request("GET", "https://api.github.com/user", headers=headers)
        emails = await _http.request("GET", "https://api.github.com/user/emails", headers=headers)
        primary = next((e for e in emails if isinstance(e, dict) and e.get("primary") and e.get("verified")), None)
        return OAuthUser(
            provider=self.name,
            id=str(info["id"]),
            email=primary["email"] if primary else None,
            email_verified=primary is not None,
            name=info.get("name") or info.get("login"),
            picture=info.get("avatar_url"),
            raw=info,
        )


def oidc(name: str, issuer: str, *, client_id: str, client_secret: str, scopes: tuple[str, ...] = ()) -> Provider:
    """Any OpenID Connect provider (Okta, Auth0, Keycloak, GitLab, ...), configured from ``issuer``."""
    return Provider(name, client_id, client_secret, ("openid", "email", "profile", *scopes), issuer=issuer)


def google(*, client_id: str, client_secret: str, scopes: tuple[str, ...] = ()) -> Provider:
    """Sign in with Google (OpenID Connect)."""
    return oidc(
        "google", "https://accounts.google.com", client_id=client_id, client_secret=client_secret, scopes=scopes
    )


def microsoft(*, client_id: str, client_secret: str, tenant: str = "common", scopes: tuple[str, ...] = ()) -> Provider:
    """Microsoft accounts and Entra ID. ``tenant``: ``"common"``, ``"consumers"``, ``"organizations"`` or an id."""
    base = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0"
    return Provider(
        "microsoft",
        client_id,
        client_secret,
        ("openid", "email", "profile", *scopes),
        authorize_url=f"{base}/authorize",
        token_url=f"{base}/token",
        userinfo_url="https://graph.microsoft.com/oidc/userinfo",
    )


def github(*, client_id: str, client_secret: str, scopes: tuple[str, ...] = ()) -> Provider:
    """Sign in with GitHub. ``scopes`` are asked for in addition to ``read:user`` and ``user:email``."""
    return GitHub(
        "github",
        client_id,
        client_secret,
        ("read:user", "user:email", *scopes),
        authorize_url="https://github.com/login/oauth/authorize",
        token_url="https://github.com/login/oauth/access_token",
    )


class Apple(Provider):
    """Sign in with Apple.

    The callback arrives as a signed form POST (``response_mode=form_post``), there is no
    userinfo endpoint (the identity lives in the ID token) and the client secret is a JWT
    signed with the private key of a Services ID, generated for every token request.
    """

    def __init__(
        self, *, client_id: str, team_id: str, key_id: str, private_key: str, scopes: tuple[str, ...] = ()
    ) -> None:
        super().__init__(
            "apple",
            client_id,
            "",  # a fresh JWT is generated per token request in ``secret``
            ("openid", "name", "email", *scopes),
            authorize_url="https://appleid.apple.com/auth/authorize",
            token_url="https://appleid.apple.com/auth/token",
            pkce=False,
            response_mode="form_post",
        )
        self.team_id = team_id
        self.key_id = key_id
        self.private_key = private_key
        self.secret_lifetime = 300  # seconds: each token request gets a fresh one

    def secret(self) -> str:
        """A client secret for one token request: a short-lived JWT signed with the Services ID's key.

        Raises ``ImportError`` without the ``cryptography`` package, and ``TypeError`` if the key is not an EC key.
        """
        try:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec
        except ImportError as e:
            msg = 'Sign in with Apple needs the cryptography package: pip install "rational[crypto]"'
            raise ImportError(msg) from e

        now = int(time.time())
        claims = {
            "iss": self.team_id,
            "iat": now,
            "exp": now + self.secret_lifetime,
            "aud": "https://appleid.apple.com",
            "sub": self.client_id,
        }
        key = serialization.load_pem_private_key(self.private_key.encode(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey):
            raise TypeError("Sign in with Apple needs the EC P-256 key of a Services ID")
        return es256_jwt(key, claims, kid=self.key_id)

    async def identify(self, tokens: dict[str, Any], *, nonce: str, form_user: str | None = None) -> OAuthUser:
        """Who signed in, from the ID token: Apple has no userinfo endpoint."""
        return self.from_id_token(tokens["id_token"], nonce=nonce, form_user=form_user)

    async def user(self, access_token: str) -> OAuthUser:
        """Apple has no userinfo endpoint; :meth:`identify` reads the ID token instead."""
        raise NotImplementedError("Sign in with Apple names the person in the ID token: use identify()")

    def from_id_token(self, id_token: str, *, nonce: str, form_user: str | None = None) -> OAuthUser:
        """Who signed in, from the ID token the token endpoint returned.

        The token came straight from Apple over HTTPS, so its signature need not be checked
        (OpenID Connect Core 3.1.3.7); its issuer, audience, expiry and nonce still are.
        """
        claims = _id_token_claims(id_token)
        if claims.get("iss") != "https://appleid.apple.com" or claims.get("aud") != self.client_id:
            raise ValueError("the ID token is not for this app")
        if claims.get("nonce") != nonce or float(claims.get("exp", 0)) < time.time():
            raise ValueError("the ID token is stale or for another sign-in")
        name = None
        if form_user:  # first sign-in only: the person's name arrives as a form field
            try:
                person = json.loads(form_user).get("name", {})
                name = " ".join(p for p in (person.get("firstName"), person.get("lastName")) if p) or None
            except (ValueError, TypeError, AttributeError):
                pass  # it is only a name, and the browser could have sent anything
        return OAuthUser(
            provider=self.name,
            id=str(claims["sub"]),
            email=claims.get("email"),
            email_verified=claims.get("email_verified") in (True, "true"),  # Apple sends either
            name=name,
            picture=None,
            raw=claims,
        )


async def _provider_answer(request: Request) -> dict[str, str]:
    """The parameters the provider sent back: a form post (Apple) or the query string of a redirect."""
    if request.method == "POST":
        body = (await request.body()).decode("utf-8", "replace")
        return {k: v[0] for k, v in parse_qs(body).items()}
    return dict(request.query_params)


def _id_token_claims(id_token: str) -> dict[str, Any]:
    parts = id_token.split(".")
    if len(parts) != 3:
        raise ValueError("malformed ID token")
    claims = json.loads(b64url_decode(parts[1]))
    if not isinstance(claims, dict):
        raise ValueError("malformed ID token")
    return claims


def apple(*, client_id: str, team_id: str, key_id: str, private_key: str, scopes: tuple[str, ...] = ()) -> Apple:
    """Sign in with Apple. ``private_key`` is the PEM text of the Services ID key."""
    return Apple(client_id=client_id, team_id=team_id, key_id=key_id, private_key=private_key, scopes=scopes)


OnLogin = Callable[["Context", OAuthUser], Any | Awaitable[Any]]


class OAuth:
    """Adds ``{path}/<provider>/login`` and ``{path}/<provider>/callback`` to ``app``.

    ``on_login(context, person)`` returns what to store with ``session.login`` (a user id, say),
    or ``None`` to refuse. It may also raise ``redirect("/somewhere")`` to go on without signing in yet (to
    the two-factor page). ``base_url`` is the site's public address, used for the redirect URI. ``rate`` is
    how often one address may start a sign-in, and finish one: each time calls the provider.
    """

    rate = parse_rate("60/minute")

    def __init__(self, app: App, *, base_url: str, on_login: OnLogin, path: str = "/auth", after: str = "/") -> None:
        self.app = app
        self.base_url = base_url.rstrip("/")
        self.on_login = on_login
        self.path = "/" + path.strip("/")
        self.after = after
        self.providers: dict[str, Provider] = {}
        app.fastapi.add_api_route(
            f"{self.path}/{{provider}}/login", self._login, methods=["GET"], include_in_schema=False
        )
        app.fastapi.add_api_route(
            f"{self.path}/{{provider}}/callback", self._callback, methods=["GET", "POST"], include_in_schema=False
        )

    def add(self, provider: Provider) -> Provider:
        """Register ``provider`` under its name and return it."""
        self.providers[provider.name] = provider
        return provider

    def login_url(self, provider: str, *, next: str | None = None) -> str:
        """The link that starts signing in with ``provider``, coming back to ``next`` afterwards."""
        query = f"?{urlencode({'next': next})}" if next else ""
        return f"{self.path}/{provider}/login{query}"

    def redirect_uri(self, provider: str) -> str:
        """The callback URL of ``provider``, built from ``base_url``: the one to register with the provider."""
        return f"{self.base_url}{self.path}/{provider}/callback"

    async def _login(self, request: Request, provider: str) -> Response:
        chosen = self.providers.get(provider)
        if chosen is None:
            return await self._fail(request, 404, Message("rw.signin.unknown_provider"))
        try:
            await self.app.limiter.hit("rational.oauth.login", self.rate, Context(self.app, request))
            await chosen.endpoints()
        except TooManyRequests as e:
            return await self._fail(request, e.status, e.message)
        except (_http.HTTPError, KeyError, TypeError, ValueError):  # ValueError: another issuer answered
            log.warning("could not start signing in with %s", provider, exc_info=True)
            return await self._fail(request, 502, Message("rw.signin.failed", provider=provider))
        verifier = secrets.token_urlsafe(48)
        flow = {
            "provider": provider,
            "state": secrets.token_urlsafe(24),
            "nonce": secrets.token_urlsafe(24),
            "verifier": verifier,
            "next": local_path(request.query_params.get("next"), self.after),
        }
        challenge = b64url_encode(hashlib.sha256(verifier.encode()).digest())
        params = {
            "response_type": "code",
            "client_id": chosen.client_id,
            "redirect_uri": self.redirect_uri(provider),
            "scope": " ".join(chosen.scopes),
            "state": flow["state"],
            "nonce": flow["nonce"],
            **chosen.extra_params,
        }
        if chosen.response_mode:
            params["response_mode"] = chosen.response_mode
        if chosen.pkce:
            params["code_challenge"] = challenge
            params["code_challenge_method"] = "S256"
        response = RedirectResponse(f"{chosen.authorize_url}?{urlencode(params)}", status_code=303)
        # The flow lives in a short-lived signed cookie, not the session: Apple answers with a
        # cross-site form POST, which carries only SameSite=None cookies. Tying the state to this
        # browser's cookie is what stops another site from completing a sign-in for it.
        cross_site = chosen.response_mode == "form_post"
        response.set_cookie(
            _FLOW_COOKIE,
            self.app.signer("rational.oauth.flow").sign(flow),
            max_age=int(_FLOW_TTL),
            path=base_path(request) + self.path,
            httponly=True,
            secure=cross_site or self.app.cookie_secure(request),
            samesite="none" if cross_site else "lax",
        )
        return response

    async def _callback(self, request: Request, provider: str) -> Response:
        flow: Any = None
        with contextlib.suppress(InvalidToken):
            flow = self.app.signer("rational.oauth.flow").unsign(
                request.cookies.get(_FLOW_COOKIE, ""), max_age=_FLOW_TTL
            )
        ctx = await self.app.context_for(request)
        async with self.app.session_lock(ctx):
            response = await self._complete(request, provider, ctx, flow)
        response.delete_cookie(_FLOW_COOKIE, path=base_path(request) + self.path)  # one use, even when signing in fails
        await self.app.finish(request, response, ctx)
        return response

    async def _complete(self, request: Request, provider: str, ctx: Context, flow: Any) -> Response:
        chosen = self.providers.get(provider)
        if request.method == "POST" and (chosen is None or chosen.response_mode != "form_post"):
            return await self._fail(request, 405, Message("rw.signin.invalid_link"))
        query = await _provider_answer(request)  # Apple answers with a form post, the others with a redirect
        if chosen is None or not isinstance(flow, dict) or flow.get("provider") != provider:
            return await self._fail(request, 400, Message("rw.signin.invalid_link"))
        if not same_text(str(query.get("state", "")), str(flow["state"])):
            return await self._fail(request, 400, Message("rw.signin.invalid_link"))
        if "error" in query or "code" not in query:
            return await self._fail(request, 400, Message("rw.signin.cancelled"))
        try:
            await self.app.limiter.hit("rational.oauth.callback", self.rate, ctx)
            form_user = query.get("user") if request.method == "POST" else None  # Apple: the name, first time only
            person = await self._person(chosen, provider, query, flow, form_user)
        except TooManyRequests as e:
            return await self._fail(request, e.status, e.message)
        except (_http.HTTPError, KeyError, TypeError, ValueError, AttributeError):  # a service's unexpected answer
            log.warning("signing in with %s failed: check its client id, secret and answer", provider, exc_info=True)
            return await self._fail(request, 502, Message("rw.signin.failed", provider=provider))
        try:
            principal = await maybe_await(self.on_login(ctx, person))
        except Redirect as e:  # not signed in yet: to the two-factor page, say
            return redirect_response(request, e)
        except RationalError as e:
            return await self._fail(request, e.status, e.message)
        if principal is None:
            return await self._fail(request, 403, Message("rw.signin.not_allowed"))
        ctx.session.login(principal)
        return RedirectResponse(base_path(request) + flow["next"], status_code=303)

    async def _person(
        self, chosen: Provider, provider: str, query: dict[str, str], flow: dict[str, Any], form_user: str | None
    ) -> OAuthUser:
        """Exchange the code for tokens, and learn from them who signed in."""
        tokens = await _http.request(
            "POST",
            chosen.token_url,
            form={
                "grant_type": "authorization_code",
                "code": query["code"],
                "redirect_uri": self.redirect_uri(provider),
                "client_id": chosen.client_id,
                "client_secret": chosen.secret(),
                **({"code_verifier": flow["verifier"]} if chosen.pkce else {}),
            },
        )
        return await chosen.identify(tokens, nonce=flow["nonce"], form_user=form_user)

    async def _fail(self, request: Request, status: int, message: str) -> Response:
        from .pages import error_page

        return await error_page(self.app, request, status, message)
