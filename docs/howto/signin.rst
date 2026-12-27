Sign-in, end to end
===================

This guide builds a complete sign-in: sign up, sign in, pages only signed-in people can see, sign
out, a service that checks who is calling, and a password reset by email. It ends with what to
change for production and where "Sign in with Google" fits.

The whole app is one file, ``docs/howto/code/signin.py`` in the repository, and the test suite
runs it. Its user table is a Python ``dict`` so that the file runs on its own; each function that
touches it is the one you would point at your database (see :doc:`/batteries/data`).

You need ``pip install rational``. Save the file as ``signin.py`` and run it:

.. code-block:: console

   $ python signin.py --dev

Open http://127.0.0.1:8000/signup.

How it fits together
--------------------

A visitor has a **session**: a record on the server that the browser finds through an opaque
``rw_sid`` cookie (``HttpOnly``, ``SameSite=Lax``, ``Secure`` over HTTPS). Signing in means putting the
user's id in that session with ``session.login(user_id)``. Everything else follows from that:

* an **authenticator** (``@app.authenticate``) turns the session into the user object, once per request;
* ``auth="required"`` on a page or ``@remote`` method refuses visitors with no user;
* ``session.logout()`` clears the session.

``login`` and ``logout`` give the session a new id, so an id an attacker planted before sign-in is useless afterwards,
and every event, and every API call other than a ``GET``, is also checked with a CSRF token. You do not write any of
that.

1. Store users, and hash passwords
----------------------------------

Never store a password. Store the result of :func:`~rational.security.ahash_password` (scrypt with a
random salt). Hashing takes about a quarter of a second on purpose; the ``a`` functions do it on
worker threads, so other requests keep running.

.. literalinclude:: code/signin.py
   :start-at: USERS: dict
   :end-at: return next(

2. Say who is signed in
-----------------------

The session stores only the user's id. The authenticator loads the user from it on every request,
so a deleted account stops working at once, and returns only what pages should see: never the
password hash.

.. literalinclude:: code/signin.py
   :start-at: app = App(
   :end-at: session["stamp"] =

``session_stamp`` is a short text that changes with the password. ``start_session`` keeps it in the session, and
the authenticator refuses a session with an old one, so choosing a new password signs out every other browser,
an intruder's included.

``App(login_path="/login")`` is where ``auth="required"`` pages send anonymous visitors.
Components read the user with ``self.context.user``; services with ``self.user``.

3. Sign up
----------

A form handler whose parameter is a Pydantic model is validated before it runs. Wrong input goes back to
the browser as messages under the right fields, and the handler never sees it. For a rule a type
cannot say, raise :class:`~rational.FieldError`:

.. literalinclude:: code/signin.py
   :pyobject: SignUpForm

.. literalinclude:: code/signin.py
   :pyobject: SignUp.create
   :dedent: 4

The visitor is signed in at once and sent to ``/account``. Check what you should see: fill the form
with a short password and the message appears under the password field; use a good one and you land on
the account page.

4. Sign in
----------

.. literalinclude:: code/signin.py
   :pyobject: Login.sign_in
   :dedent: 4

Four details matter:

* ``averify_password(password, None)`` is what you pass when there is no such user. It does the same work
  and answers no, so a failed sign-in takes as long for an address that has no account as for one that
  has, and does not tell anyone who is registered. The message is the same too.
* ``@limit("5/minute")`` allows five attempts per minute from one address (``per="user"`` and
  ``per="session"`` are the other choices). Past it the visitor gets "Too many requests; try again in
  N s" (HTTP 429). Behind a proxy, list the proxy in ``FORWARDED_ALLOW_IPS`` or every visitor shares
  one address; see :doc:`proxy`.
* ``app.limiter.hit(..., key=email)`` counts the attempts on *one account*, from all addresses together: whoever
  guesses from a thousand machines gets 30 tries an hour, not 5 a minute from each. The price is that they can
  use up those tries for the owner, who can still get in with "Forgot your password?".
* ``self.next_url`` comes from ``?next=...``, which the login page reads in ``mount()``, because an event
  handler's request is the event and not the page. :func:`~rational.local_path` keeps it on this site, so
  a crafted link cannot send people elsewhere after sign-in (see :doc:`routing`).

.. literalinclude:: code/signin.py
   :pyobject: Login.mount
   :dedent: 4

5. Protect pages, and sign out
------------------------------

``auth="required"`` is all a page needs:

.. literalinclude:: code/signin.py
   :start-at: @router.page("/account"
   :end-at: self.navigate("/login")

An anonymous visitor who opens ``/account`` is redirected to ``/login?next=/account``. A visitor who signs
out in another tab, then clicks something here, is sent to sign in again instead of the handler running.
Without ``login_path`` the page answers 401 instead of redirecting.

Check what you should see: sign in, open ``/account`` ("Hello, Ada"), press **Sign out**, then open
``/account`` again; you are back at the sign-in page.

``logout()`` clears everything in the session, not only the user: a cart kept there goes too.

6. A service, and who may call it
---------------------------------

Put the operations on your data in a :class:`~rational.backend.Service`. Marked ``@remote`` they are also a
JSON API under ``/api``, and ``auth="required"`` makes that API answer 401 to anyone not signed in:

.. literalinclude:: code/signin.py
   :pyobject: AccountService

.. warning::

   ``auth="required"`` is enforced where a *request* arrives: the HTTP endpoint, and a client
   component's ``await self.remote(...)``. Calling the method from a server component in process,
   ``await self.use(AccountService).whoami()``, runs it as ordinary Python and checks nothing. The
   same goes for ``@limit``. A page or handler that calls a service must apply its own rules:

   * Put ``auth="required"`` on the page, so the handlers on it only run for signed-in visitors.
   * In every service method that must never run for an anonymous caller, call ``self.require_user()``
     first, as ``whoami`` does. It raises :class:`~rational.errors.Unauthorized` (HTTP 401) when nobody is
     signed in, whichever way the method was reached.
   * Put ``@limit`` on the handler too, if a rate limit matters.

   Authorization (whose row is it?) always belongs in the service method: check ``self.user`` against the
   owner, as the ``todos`` example does.

7. Forgotten passwords
----------------------

:class:`~rational.accounts.Accounts` sends the emails (password reset, address verification, one-time
sign-in links) with signed, expiring links. You give it the four lookups for your user model; it does the
rest. It needs a :class:`~rational.mail.Mailer`; ``Console()`` logs messages instead of sending them, which
is what you want while developing.

.. literalinclude:: code/signin.py
   :start-at: mailer = Mailer(
   :end-at: accounts = UserAccounts(

The users here are dicts, so the class also says where their id, email address and password hash are
(``user_id``, ``email_of`` and ``password_of``). For objects with ``id``, ``email`` and ``password``
attributes the defaults work, and you write only ``find``, ``get`` and ``save_password``.

Two pages use it. The first asks for the address and answers the same whether or not the address has an
account, so it cannot be used to find out who is registered:

.. literalinclude:: code/signin.py
   :pyobject: ForgotPassword.send
   :dedent: 4

The link in the email opens ``/reset-password?token=...`` (the path is ``Accounts.reset_path``). The second page
takes the new password:

.. literalinclude:: code/signin.py
   :pyobject: ResetPassword.save
   :dedent: 4

``accounts.reset`` checks the token, enforces a minimum length (``FieldError`` otherwise), stores the new hash through
``save_password`` and returns the user. A reset link works once and for an hour, because it is tied to the old
password. Try it: ask for a link on ``/forgot-password``, copy it from the terminal where ``signin.py`` runs, open it
and choose a new password; using the same link again says, when you save, that it has expired.

For verification emails and sign-in links, see :doc:`/batteries/accounts`; both work the same way.

Before you go to production
---------------------------

.. list-table::
   :widths: 30 70

   * - Secret key
     - The reset links are signed with the app's secret. In ``--dev`` a temporary one is made up; in
       production the app refuses to sign without one. Set ``RATIONAL_SECRET_KEY`` to at least 32
       random bytes (``python -c "import secrets; print(secrets.token_urlsafe(32))"``) and keep it
       out of the repository. See :doc:`/batteries/secrets-and-cookies` for rotating it.
   * - Sessions that survive
     - Sessions live in memory: a restart signs everyone out, and several workers do not share them.
       Use ``App(session_store=PersistentSessionStore(...))`` (:doc:`/running`). The checklist in
       :doc:`workers` covers the rest.
   * - HTTPS
     - Cookies are ``Secure`` over HTTPS. Behind a proxy, it must send ``X-Forwarded-Proto``, and its
       address must be in ``FORWARDED_ALLOW_IPS`` (:doc:`proxy`).
   * - Real email
     - Replace ``Console()`` with ``SMTP(...)``, ``Resend(...)`` or ``Postmark(...)``, and give the
       mailer ``jobs=`` so failures retry (:doc:`/batteries/email`).
   * - ``base_url``
     - Links in emails start with ``Accounts(base_url=...)``: your public address, not
       ``http://127.0.0.1:8000``.
   * - Your database
     - Replace ``USERS`` and ``find_by_email`` with queries, make email unique in the table, and treat a
       unique-violation as the "already exists" error (two sign-ups can race).

Where "Sign in with Google" fits
--------------------------------

:class:`~rational.oauth.OAuth` (:doc:`/batteries/oauth`) replaces steps 3 and 4, not the rest. A person
signs in at the provider, and your ``on_login`` function turns who they are into a user id, creating the
user if needed. What ``on_login`` returns is what ``session.login`` stores, so the authenticator, ``auth="required"``,
sign-out and services all work unchanged:

.. code-block:: python

   async def on_login(context, person):          # person: provider, id, email, email_verified, name...
       user = find_or_create_user(person)         # by (person.provider, person.id): see the OAuth page
       if user is None:
           return None                            # refuse
       start_session(context.session, user)       # with the stamp that current_user looks for
       return user["id"]                          # what the session stores

   oauth = OAuth(app, base_url="https://shop.example", on_login=on_login)
   oauth.add(google(client_id=GOOGLE_ID, client_secret=GOOGLE_SECRET))

Recognize people by ``person.id`` and the provider, not by email address. Anyone can sign up here with somebody
else's address: if "Sign in with Google" then joined that account, its real owner would share it with whoever
set its password. :doc:`/batteries/oauth` shows the safe order. Keep the password form next to it, or drop it.

Testing the flow
----------------

:mod:`rational.testing` signs in the way a browser does, with cookies and CSRF tokens included, so
``tests/test_howto.py`` in the repository tests this app with no browser:

.. code-block:: python

   with TestClient(app) as client:
       client.open("/signup").submit({"name": "Ada", "email": "ada@example.com", "password": "correct horse"})
       assert "Hello, Ada" in client.open("/account").text

Next
----

* :doc:`routing` covers ``next``, redirects and 404s.
* :doc:`/security` explains the model behind sessions and CSRF.
* :doc:`workers` is the checklist for running more than one process.

The whole file
--------------

.. literalinclude:: code/signin.py
   :caption: signin.py
