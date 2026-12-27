Two-factor sign-in
==================

A stolen password is not enough to sign in when a second step asks for a code from an authenticator app
(Google Authenticator, Microsoft Authenticator, 1Password, Aegis and others). :class:`~rational.twofactor.TwoFactor`
checks those codes (TOTP, RFC 6238) and runs the second step; recovery codes let people in when their phone is
lost.

.. code-block:: python

   from rational.twofactor import TwoFactor

   two_factor = TwoFactor(app, issuer="Shop")   # "Shop" is how the authenticator app names your site

The QR code a person scans needs ``pip install "rational[twofactor]"`` (segno, a small pure-Python
package). Checking codes needs nothing more.

Turning it on
-------------

On a page for signed-in users, make a secret and show it as a QR code, with the secret as text beside it for
people who type it in. Keep the secret in the page's state until the person proves the app has it, by typing
a code:

.. code-block:: python

   from rational import Column, FieldError, Form, Input, Page, State, Text, redirect
   from rational.security import Box
   from rational.twofactor import hash_recovery_code, new_recovery_codes

   box = Box(SECRET_KEY)  # pip install "rational[crypto]"

   @app.page("/account/two-factor", auth="required")
   class TurnOn(Page):
       secret = State(factory=two_factor.new_secret)
       codes = State(factory=list)

       async def confirm(self, form: CodeForm):
           user = self.context.user
           if not await two_factor.verify(form.code, self.secret, user_id=user.id):
               raise FieldError("code", "That code is not right. Check the time on your phone.")
           self.codes = new_recovery_codes()
           await save_two_factor(user, box.seal(self.secret), [hash_recovery_code(c) for c in self.codes])

       def render(self):
           if self.codes:
               return Column(Text("Keep these recovery codes somewhere safe:"), *map(Text, self.codes))
           return Column(
               two_factor.qr_code(self.secret, account=self.context.user.email),
               Text(f"Or type this key: {self.secret}"),
               Form(Input("Code from the app", name="code", autocomplete="one-time-code"), on_submit=self.confirm),
           )

Store the secret encrypted, as above: whoever reads it can make codes. Store only the hashes of the recovery
codes, and show the codes themselves once.

Signing in
----------

After the password is right, a user with a secret is only *half* signed in: ``begin`` remembers them in the
session, and the code page finishes with ``complete``, which signs them in when the code is right:

.. code-block:: python

   @limit("5/minute")
   async def sign_in(self, form: SignInForm):
       user = await find_by_email(form.email)
       if not await averify_password(form.password, user.password if user else None) or user is None:
           raise FieldError("password", "Wrong email or password")
       if user.totp_secret:
           two_factor.begin(self.context.session, user.id)
           self.navigate("/login/code")
       else:
           self.context.session.login(user.id)
           self.navigate("/account")

   @app.page("/login/code")
   class EnterCode(Page):
       def mount(self):
           if two_factor.pending(self.context.session) is None:
               raise redirect("/login")   # nobody half signed in, or too late

       @limit("5/minute", per="session")
       async def check(self, form: CodeForm):
           session = self.context.session
           user = await get_user(two_factor.pending(session))
           if user is None:
               self.navigate("/login")
               return
           result = await two_factor.complete(
               session, form.code, box.open(user.totp_secret), recovery=user.recovery_codes
           )
           if result is None:
               raise FieldError("code", "Wrong code")
           if result.recovery_code:   # each recovery code works once
               await remove_recovery_code(user, result.recovery_code)
           self.navigate("/account")

Every way in needs the second step, not only the password form: after ``accounts.reset``, ``accounts.sign_in``
and in OAuth's ``on_login``, call ``begin`` and go to the code page when the user has a secret.

The code field accepts a recovery code too. ``two_factor.cancel(session)`` forgets the half-signed-in user,
for a "Back" button.

What it guards against
----------------------

* **A code seen or stolen is used once.** A code from the app is accepted once; the same code again is
  refused, on every worker that shares the store (the app's persistent session store, by default).
* **Guessing.** After ``max_attempts`` wrong codes (5) the second step ends and the password is needed again;
  ``@limit`` on the handler slows down each try. However often someone who knows the password starts over,
  one account gets ``attempts_per_hour`` (20) codes checked an hour, from all browsers together; recovery codes,
  too long to guess, still work past that. ``pending_ttl`` (5 minutes) bounds how long the second step waits.
* **A phone whose clock is off.** Codes from the 30-second period before and after now are accepted
  (``window=1``).
* **Leaking the secrets.** Encrypt the secret at rest and keep only hashes of recovery codes, as above.

``totp(secret, at)`` gives the code for a moment, which tests use to sign in without a phone.

Reference: :mod:`rational.twofactor`.
