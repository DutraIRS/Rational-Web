Password recovery, email verification and sign-in links
=======================================================

:class:`~rational.accounts.Accounts` sends the account emails every site needs. Subclass it with
the lookups your user model needs; everything else (signed, expiring links, the messages, the
checks) is done for you::

    from rational.accounts import Accounts

    class ShopAccounts(Accounts):
        async def find(self, email):                       # the user with this address, or None
            return (await users.find(User.email == email.lower(), limit=1) or [None])[0]

        async def get(self, user_id):                      # the user with this id, or None
            return await users.get(int(user_id))

        async def save_password(self, user, password_hash):
            await users.update(user.id, password=password_hash)

        async def mark_verified(self, user):
            await users.update(user.id, verified=True)

    accounts = ShopAccounts(app, mailer, base_url="https://shop.example")

Then, from your pages and services:

* ``await accounts.send_reset(email)`` emails a link to ``/reset-password?token=...``, where
  ``await accounts.reset(token, new_password)`` sets the new password. The link is tied to the old
  password and to the address it was sent to, so it works once, for an hour, and not after either changes.
* ``await accounts.send_verification(user)`` and ``await accounts.verify(token)`` confirm an
  address (the link stops working if the address changes).
* ``await accounts.send_sign_in_link(email)`` and ``user = await accounts.sign_in(token)`` sign in
  without a password: the link works once, for 15 minutes. Follow it with
  ``session.login(accounts.user_id(user))``. Mail scanners open links to check them, so have the
  page at that link ask for a click before calling ``sign_in``.

A new password should end the sessions opened with the old one. Keep ``accounts.session_stamp(user)`` in the
session when somebody signs in, and have the authenticator refuse a session whose stamp is another::

    session.login(user.id)
    session["stamp"] = accounts.session_stamp(user)
    ...
    if session.get("stamp") != accounts.session_stamp(user):   # in @app.authenticate
        return None

A reset link and a sign-in link prove who reads the mailbox, not who holds the phone: if the user has a second
factor, follow them with ``two_factor.begin(session, user.id)`` instead of ``session.login`` (:doc:`two-factor`).

A bad, expired or used link raises :class:`~rational.security.InvalidToken`; a too-short password
raises ``FieldError("password", ...)``. The ``send_*`` methods behave the same whether or not the
address has an account, and never wait for a mail server, so they cannot be used to find out who is
registered. They send at most one message per address and purpose a minute. Give the mailer
``jobs=`` for retries (without it, a message that fails is only logged). Used links and recent messages
are remembered in the app's persistent session store, so on several workers a link still works once;
without one, pass ``store=RedisSessionDriver(url=...)``.
Paths, lifetimes and the minimum password length are class attributes; override
``reset_message``, ``verify_message`` and ``sign_in_message`` to change the wording or translate it.
