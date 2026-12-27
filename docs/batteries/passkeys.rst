Passkeys
========

A passkey signs someone in with their device's own lock (fingerprint, face or PIN) instead of a password.
The device keeps a private key that your site never sees, and the site stores only the public key, so there is
nothing to steal from your database and nothing to type into a fake site. Passkeys made on a phone sync
through iCloud Keychain or Google Password Manager. :class:`~rational.passkeys.Passkeys` makes them and checks
them (WebAuthn); it needs ``pip install "rational[crypto]"``.

.. code-block:: python

   from rational.passkeys import PasskeyError, Passkeys

   passkeys = Passkeys(app, origin="https://shop.example")

``origin`` is your site's address as the browser shows it. While developing, use
``origin="http://localhost:8000"`` and open http://localhost:8000: browsers refuse passkeys on an IP address
such as 127.0.0.1, and on ``http://`` anywhere but ``localhost``.

Adding a passkey
----------------

A signed-in user adds one with a button. The browser opens its dialog when the button is clicked, and its
answer reaches ``on_passkey``:

.. code-block:: python

   @app.page("/account/passkeys", auth="required")
   class MyPasskeys(Page):
       message = State("")

       async def added(self, response: dict):
           user = self.context.user
           try:
               key = await passkeys.verify_registration(response, user_id=user.id)
           except PasskeyError as e:
               self.message = str(e)
               return
           await save_passkey(user.id, key)
           self.message = "Passkey added"

       def render(self):
           user = self.context.user
           return Column(
               passkeys.register_button(
                   "Add a passkey", user_id=user.id, user_name=user.email,
                   exclude=passkeys_of(user.id), on_passkey=self.added,
               ),
               Text(self.message),
           )

``verify_registration`` returns a :class:`~rational.passkeys.Passkey`: store its ``credential_id``,
``public_key``, ``sign_count``, ``user_id`` and ``transports``. Make ``credential_id``
unique in your table and refuse one that is there already, never overwrite it: the ids are not secret, and
somebody could register a key of their own under yours. ``exclude`` lists the user's passkeys, so a
device that already has one says so instead of making a second. ``user_id`` is stored on the device: use the
account's id, not an email (at most 64 bytes).

Signing in
----------

The sign-in button needs no email first: the browser lists the passkeys it has for your site.

.. code-block:: python

   async def signed_in(self, response: dict):
       key = await find_passkey(passkeys.credential_id(response))   # None if unknown
       try:
           count = await passkeys.verify_sign_in(response, key)
       except PasskeyError as e:
           self.message = str(e)
           return
       await update_sign_count(key.credential_id, count)
       self.context.session.login(key.user_id)
       self.navigate("/account")

   def render(self):
       return Column(passkeys.sign_in_button("Sign in with a passkey", on_passkey=self.signed_in), ...)

Give ``allow=`` the passkeys of one account to offer only those (after the person typed their email).

When it fails
-------------

Every refusal is a :class:`~rational.passkeys.PasskeyError`: the person cancelled the dialog, the device already has a
passkey, the browser has none, or the answer is not right. Its message is in the visitor's language (the messages
``rw.passkey.*``, see :doc:`/i18n`). A handler that does not catch it lets the framework show the message in a notice
at the bottom of the window, as for any error in an event handler; one that catches it can show
``self.context.localize(e.message)`` itself. Setting state renders the button again, with a new challenge, so the next
click is a fresh try.

What is checked
---------------

* **The challenge.** Each render of a button carries a challenge the server signed. It is valid for
  ``challenge_ttl`` (15 minutes) and works once, on every worker that shares the store; a registration
  challenge is for one user, and cannot sign in.
* **The site.** The answer must come from ``origin`` (or ``extra_origins``), for your ``rp_id``, so a passkey
  for your site cannot be used on another.
* **The person.** The device must say it checked them (fingerprint, face or PIN), not only that someone
  touched it.
* **The key.** A sign-in is signed with the passkey's private key; ES256, Ed25519 and RS256 keys are
  accepted. A counter that does not go up means the key may have been copied, and is refused. (Synced passkeys always
  say 0, which is fine.)

Attestation, the device maker's certificate, is not requested: it says which device made a passkey, which
most sites do not need, and asking for it makes browsers show another prompt.

Reference: :mod:`rational.passkeys`.
