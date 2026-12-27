Roles and permissions
=====================

``auth="required"`` asks one question: is someone signed in? Roles and permissions ask a second one:
is this person allowed? You declare the answer in the same place, for every way into your app.

.. code-block:: python

   from rational import App, Page, Socket, Text, permission, requires, role
   from rational.backend import Service, remote

   app = App()

   PEOPLE = {"ada": {"admin"}, "bob": {"support"}, "cy": set()}   # a table, a column, a claim: yours


   @app.authenticate
   def current_user(ctx):
       session = ctx.peek_session()
       name = session.user if session is not None else None
       return name if name in PEOPLE else None


   @app.roles(permissions={"admin": ["tickets.close", "tickets.read"], "support": ["tickets.read"]})
   def roles_of(user):
       return PEOPLE[user]


   @app.page("/admin", auth=role("admin"))
   class Admin(Page):
       def render(self):
           return Text("Only administrators see this")


   @app.service
   class TicketService(Service):
       @remote(auth=permission("tickets.read"))
       async def open_tickets(self) -> list[str]:
           return ["Printer on fire"]

       @remote(auth=permission("tickets.close"))
       async def close(self, ticket: str) -> None: ...


   @app.socket("/ws/staff")
   class Staff(Socket):
       auth = role("admin", "support")          # any one of these

``role("a", "b")`` is satisfied by either role. ``permission(...)`` works the same way. Pass a tuple to
need several things at once: ``auth=(role("admin"), permission("tickets.close"))``.

Where roles come from
---------------------

Rational does not store roles. You tell the app where they are with :meth:`~rational.App.roles`: a
function that gets the user your authenticator returned, and returns that person's roles, as a list
or set of names (or one name). It may be ``async``, so it can ask a database.

``permissions=`` is an optional map from a role to the permissions it grants. A permission is just a
name you choose, such as ``"tickets.close"``. Checking a permission asks whether any of the user's
roles grants it. To give one person one permission, make a role for it.

Roles are looked up on every request that needs them, and nothing keeps them between requests. Do
not copy them into the session at sign-in: keep only the user's id there, and read the roles from
the database through the authenticator, as the ``user-platform`` example does. A role you take away
then stops counting at once. The same holds for roles inside a JSON Web Token: they are valid until
the token expires, so load the roles from your database in the function you give to
:meth:`Tokens.authenticator <rational.security.Tokens.authenticator>` if people must lose them sooner.

Role names are plain, case-sensitive text compared for equality. Nothing the browser sends (a query
parameter, a header, a cookie, a form field) is ever read as a role. If you take a role name from
input yourself, for example on a page where an administrator picks a role to give, check it against
your own list first: ``ctx.has_role(name)`` only asks a question and grants nothing.

Without ``app.roles``, a check that needs roles raises ``RuntimeError`` for a signed-in user. It does
not quietly refuse everyone.

One way to say it, everywhere
-----------------------------

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Entry point
     - Declaration
   * - Page
     - ``@app.page("/admin", auth=role("admin"))``, or ``auth = role("admin")`` on the class. A
       ``Router`` takes the same ``auth=``.
   * - ``@remote`` method
     - ``@remote(auth=permission("tickets.close"))``. It guards the HTTP endpoint, and a client
       component's ``await self.remote(...)`` goes through the same check.
   * - Socket
     - ``auth = role("admin")`` on the class.
   * - Event handler
     - ``@requires(role("admin"))`` on the method. Any ``async`` method of a component, service or
       socket can have it.
   * - Inside your code
     - ``await self.context.require_role("admin")``, ``await ctx.require_permission("x")`` and the
       yes-or-no versions ``await ctx.has_role("admin")``, ``await ctx.has_permission("x")``.
       A service has ``await self.require_role(...)`` too.

``auth`` also takes ``"required"``. Any other text, such as ``auth="admin"``, is an error where you
write it: it used to mean nothing, which would leave the page open.

What the visitor gets
---------------------

Someone who is not signed in is sent to your sign-in page (``App(login_path=...)``) or gets 401. Someone
who is signed in without the role gets **403** and the words "Not allowed", whatever it was they asked
for: pages, events and ``@remote`` calls all answer the same way. A WebSocket handshake is refused with a bare 403, also
for someone who is not signed in. The page is never rendered, so nothing it would have shown is in the answer.

The check is made on every request, not only when the page first loads. A page view lives on the server
for minutes. If the role is removed meanwhile:

* its events are refused with 403 and the handler does not run;
* opening its push stream again is refused, and a stream that is open ends within about fifteen seconds;
* a ``@remote`` call from it is refused;
* a socket closes at the next message, or at its next check (every ``recheck_seconds``, 30 by default);
* a page view rebuilt from a snapshot on another worker is refused.

Calling a service from your own code
------------------------------------

``await self.use(TicketService).close("42")`` calls the method directly, as plain Python. It is not
a request. Two things follow, and the framework keeps them apart on purpose:

* ``auth="required"`` guards the **HTTP endpoint** only. A call from your own code is not checked for
  sign-in. (This is how it has always worked, and the ``user-platform`` example relies on it.)
* A **role or permission** follows the method. ``@remote(auth=role(...))`` and ``@requires(...)`` are
  checked on every call, from the endpoint or from your code, against the user of the request the
  service was created for. A page that calls such a method for the wrong person gets a 403 page, and a
  job or a startup hook that has no user at all gets ``Unauthorized``. If a background task must do
  the work, put it in a method without the requirement and call that.

So a lambda such as ``on_click=lambda: self.delete(item)`` is still guarded when ``delete`` has
``@requires``, which would not be true of a check that only looked at the handler.

Checking inside code
--------------------

For rules that depend on the data, such as "an editor may change only their own posts", check in your
method:

.. code-block:: python

   class PostService(Service):
       @remote(auth="required")
       async def rename(self, post_id: int, title: str) -> None:
           post = await self.db_post(post_id)
           if post.author != self.user and not await self.context.has_role("admin"):
               raise Forbidden("Not your post")
           ...

``require_role`` and ``require_permission`` return the user, so
``user = await ctx.require_role("admin")`` works too. They raise :class:`~rational.Unauthorized`
(401) when nobody is signed in and :class:`~rational.Forbidden` (403) when the person lacks the role.

Static export and sitemaps
--------------------------

A page with any ``auth`` is left out of a static export (``--export``) and of the sitemap, as pages with
``auth="required"`` always were.

Testing
-------

Sign in through your own login page with :class:`~rational.testing.TestClient`, then change the person's
roles in your data and send the next event or call: it is refused at once. ``tests/test_roles.py`` in
the repository does this for every entry point.
