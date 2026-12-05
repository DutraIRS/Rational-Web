Sign in with Google, GitHub or Microsoft
========================================

:class:`~rational.oauth.OAuth` adds sign-in through other providers, ending in ``session.login``::

    from rational.oauth import OAuth, github, google, microsoft

    async def on_login(context, person):        # an OAuthUser: id, email, email_verified, name, ...
        if not person.email_verified:
            return None                          # refuse
        user = await find_or_create_user(person.email, name=person.name)
        return user.id                           # what session.login stores

    oauth = OAuth(app, base_url="https://shop.example", on_login=on_login)
    oauth.add(google(client_id=GOOGLE_ID, client_secret=GOOGLE_SECRET))
    oauth.add(github(client_id=GITHUB_ID, client_secret=GITHUB_SECRET))

    ButtonLink("Sign in with Google", href=oauth.login_url("google", next="/orders"))

Register ``https://shop.example/auth/<provider>/callback`` as the redirect URI with each provider.
Every sign-in carries a one-time ``state`` kept in a short-lived signed cookie (so another site
cannot complete a sign-in for you), a nonce and a PKCE challenge, and the person's identity is
fetched from the provider over HTTPS. ``next`` only accepts paths on this site. ``on_login`` may
raise a :class:`~rational.errors.RationalError` to refuse with its own message.
``microsoft(tenant=...)`` covers Microsoft accounts and Entra ID; ``oidc(name, issuer, ...)`` any
OpenID Connect provider (Okta, Auth0, Keycloak, GitLab, ...). GitHub gives the verified primary
email. Microsoft does not report whether an address is verified, so ``person.email_verified`` is
false there: recognize its users by ``person.id`` instead.

Sign in with Apple
------------------

Apple deviates from the redirect flow: the answer arrives as a signed form POST, the client
secret is a JWT signed with a Services ID key for every token request, and there is no userinfo
endpoint — the identity comes from the ID token::

    from rational.oauth import apple

    oauth.add(apple(
        client_id="com.example.web",          # the Services ID
        team_id="TEAM123",
        key_id="KEY1",
        private_key=APPLE_KEY_PEM,            # the .p8 contents
    ))                                        # needs: pip install "rational[crypto]"

Apple sends the person's name only on the first sign-in, as a form field; ``OAuthUser.name``
carries it then. Afterwards only the stable ``sub`` and (relay) email remain. The ID token's
issuer, audience, expiry and nonce are checked. Apple only works over HTTPS: its cross-site POST
carries just the ``SameSite=None; Secure`` cookie that holds the sign-in state (every provider's
state lives in that short-lived signed cookie, so no session is needed until sign-in succeeds).
