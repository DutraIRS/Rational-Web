Signing people in
=================

Passwords are hashed with scrypt and a random salt; store the hash, never the password::

    from rational import FieldError
    from rational.security import ahash_password, averify_password

    user.password = await ahash_password(form.password)
    ...
    if not await averify_password(form.password, user.password if user else None) or user is None:
        raise FieldError("password", "Wrong email or password")
    self.context.session.login(user.id)      # new session id, against session fixation

Hashing takes about a quarter of a second and 16 MiB, on purpose. ``ahash_password`` and
``averify_password`` do it on a few worker threads, so other requests keep running and a burst of
sign-ins waits its turn; plain ``hash_password`` and ``verify_password`` are for scripts and
``threaded`` handlers. Pass ``None`` when there is no such user: it does the same work and says no,
so the time a failed sign-in takes does not tell who has an account.

``session.login(user_id)`` and ``session.logout()`` are all a browser app needs: the session cookie is
``HttpOnly``, and every event, and every API call other than a ``GET``, is CSRF-checked.
``auth="required"`` on a page or a ``@remote`` method refuses anonymous visitors. To load the user object once per
request, install an authenticator::

    from rational.backend import Repository

    @app.authenticate
    async def current_user(ctx):
        user_id = ctx.session.user if ctx.peek_session() else None
        return await Repository(ctx.db, User).get(user_id) if user_id else None

Put ``@limit`` on every handler or method that checks or hashes a password. ``app.limiter.hit(..., key=email)``
also counts the attempts on one account, whatever addresses they come from (:doc:`/howto/signin`).

Sessions
--------

``self.context.session`` is a dict that survives between requests of one browser. It lives in memory
by default; give the app a persistent store for several workers and restarts (see :doc:`/running`).

A session ends ``App(session_ttl=...)`` (a day) after the browser got it, however much it is used, so a stolen
id does not work for ever. Signing in keeps what an anonymous visitor had in it, such as a cart; signing in as
*somebody else* clears it first. To sign out a user's other browsers when their password changes, keep
``accounts.session_stamp(user)`` in the session and compare it in the authenticator (:doc:`accounts`).

API clients and JSON Web Tokens
-------------------------------

Mobile apps and other servers send a bearer token instead of a cookie. :class:`~rational.security.Tokens`
issues and verifies JWTs (HS256, with expiry and issuer checks; the token cannot choose its own
algorithm)::

    from rational.security import Tokens

    tokens = Tokens(SECRET, issuer="shop", ttl=3600)
    app.authenticate(tokens.authenticator(lambda claims: load_user(claims["sub"])))

    @app.service
    class Auth(Service):
        @remote()
        @limit("5/minute")                       # from rational.bots: this checks passwords too
        async def token(self, email: str, password: str) -> dict:
            user = await check_credentials(email, password)
            return {"token": tokens.issue(str(user.id), role=user.role)}

Requests with ``Authorization: Bearer <token>`` are then signed in as that user; requests without one
fall back to the session.
