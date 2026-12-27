Notifications
=============

One call tells a user something three ways: in the app, by email, and on their phone or computer even when
your site is closed (web push).

.. code-block:: python

   from rational.notifications import Notifier

   notifier = Notifier(app, mailer=mailer, web_push=web_push, base_url="https://shop.example")

   await notifier.send(
       user.id, "Your order shipped", "It arrives on Friday.",
       url="/orders/42",          # opened from the notification, in the app, the email and the push
       email=user.email,          # leave it out for no email
   )

``mailer`` (see :doc:`email`) and ``web_push`` are optional: without them, notifications are in-app only. A
failed email or push is logged, never raised, so a notification never breaks the request that sent it.

In the app
----------

``notifier.recent(user_id)`` lists the user's newest notifications, ``notifier.unread(user_id)`` counts the
unread ones, and ``notifier.mark_read(user_id, ids)`` marks some read (all of them without ``ids``). A
notifications page is a few lines:

.. code-block:: python

   @app.page("/notifications", auth="required")
   class Inbox(Page):
       async def mount(self):
           self.items = await notifier.recent(self.context.session.user)
           await notifier.mark_read(self.context.session.user)

       def render(self):
           return Column(*[Link(n.title, href=n.url or "#") for n in self.items])

:class:`~rational.notifications.NotificationBell` is a link with the unread count, for the header of every
page. It updates by itself as notifications arrive, from any request or background job, and on every worker
when the app has a bus (``App(bus=...)``, see :doc:`/running`) and a shared store (``SQLNotificationStore``, below):

.. code-block:: python

   NotificationBell(notifier=notifier, href="/notifications")

It shows nothing to visitors who are not signed in. Screen readers hear "Notifications, 2 unread", in the
visitor's language (the messages ``rw.notifications.*``, see :doc:`/i18n`).

Notifications are kept in this process's memory by default, the newest 200 of each user. To keep them across
restarts and share them between workers, store them in the database:

.. code-block:: python

   from rational.notifications import SQLNotificationStore

   notifier = Notifier(app, store=SQLNotificationStore(db), ...)

Its two tables, ``rational_notifications`` and ``rational_push_subscriptions``, are created on first use.

On the user's devices (web push)
--------------------------------

Web push reaches a device with your site closed. It needs three things:

1. A VAPID key, made once and kept secret like ``RATIONAL_SECRET_KEY``::

      python -c "from rational.webpush import new_vapid_key; print(new_vapid_key())"

   .. code-block:: python

      from rational.webpush import WebPush

      web_push = WebPush(private_key=os.environ["VAPID_PRIVATE_KEY"], contact="mailto:admin@shop.example")

   ``contact`` is how push services reach you about your messages. Web push needs
   ``pip install "rational[crypto]"``.

2. A service worker to show the notifications: :doc:`/pwa` (``Pwa(app, ...)``) installs one. Its first icon
   is shown with each notification, and a click opens the notification's ``url``.

3. The user's permission, asked with a button on a page of theirs:

   .. code-block:: python

      async def subscribed(self, subscription: dict):
          try:
              await notifier.subscribe(self.context.session.user, subscription)
          except PushError as e:
              self.message = self.context.localize(e.message)   # "Notifications are blocked for this site."
              return
          self.message = "Notifications are on for this device"

      def render(self):
          return Column(
              notifier.subscribe_button("Turn on notifications", on_subscribe=self.subscribed),
              Text(self.message),
          )

   A refusal is a :class:`~rational.webpush.PushError` with a message in the visitor's language
   (``rw.push.*``); left uncaught, it is shown in a notice at the bottom of the window. The button asks for
   permission only after a click, as Firefox and Safari require. Safari on iPhone shows web push only
   for apps added to the home screen.

Each of the user's devices is a subscription; ``send`` pushes to all of them, and forgets the ones the push
service says expired.

What is checked
---------------

* **Where pushes go.** A subscription comes from the browser, so its address is checked against the push
  services of Chrome, Edge, Firefox and Safari before the server sends anything: a forged subscription cannot
  make your server call an address of its choosing. ``WebPush(services=...)`` changes the list.
* **What the push service sees.** Each message is encrypted for the device (RFC 8291): the push service
  carries it but cannot read it. Keep messages short: one carries at most 3993 bytes.
* **Who sent it.** Requests are signed with your VAPID key (RFC 8292), so only your server can push to your
  users' subscriptions.
* **Links.** A notification's ``url`` must be a path in your app, so a notification cannot send someone to
  another site.

Reference: :mod:`rational.notifications`, :mod:`rational.webpush`.
