Secrets and cookies
===================

Secrets
-------

Signed and encrypted values need a long random secret: ``App(secret_key=...)`` or the
``RATIONAL_SECRET_KEY`` environment variable. To replace a key without signing everyone out or
breaking links already sent, make the new one current and keep the old one for a while:
``App(secret_key=NEW, old_secret_keys=[OLD])`` or ``RATIONAL_OLD_SECRET_KEYS`` (comma-separated).
New values are signed with the current key; values signed with an old one still verify, in
cookies, reset and sign-in links, form checks and checkout links alike (``app.signer(salt)``
gives your own code the same behavior). Make one with
``python -c "import secrets; print(secrets.token_urlsafe(32))"``. In ``--dev`` a temporary one is
made up if none is set; in production the app refuses to sign without one. A key under 32 bytes, current or
old, is a ``ValueError`` when the app is created.

:class:`~rational.security.Signer` makes values tamper-proof (readable, not changeable), optionally
expiring: links in emails, unsubscribe tokens. :class:`~rational.security.Box` encrypts values the
client may hold but not read (AES-256-GCM).

Cookies
-------

``self.context.cookies`` reads the request's cookies and sets the response's, in components, pages
and services alike::

    cookies = self.context.cookies
    cookies.set("last_tab", "billing")                        # plain text
    cookies.set("cart", {"items": [3, 7]}, signed=True)       # readable, not changeable
    cookies.set("draft", {"secret": 1}, encrypted=True)       # neither readable nor changeable
    cart = cookies.get("cart", signed=True, default={"items": []})
    cookies.delete("last_tab")

Defaults: ``HttpOnly``, ``SameSite=Lax``, ``Secure`` over HTTPS. A forged or tampered signed cookie
reads as missing, and so does the value of one cookie copied into another. ``get(..., max_age=60)`` refuses a
signed or encrypted value set more than a minute ago, whatever the browser says. Names starting with ``rw_``
belong to the framework (``rw_sid``, ``rw_theme``, ``rw_lang``, ``rw_oauth``), so they cannot be overwritten by accident.
