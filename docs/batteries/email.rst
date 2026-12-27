Email
=====

:class:`~rational.mail.Mailer` sends messages written as components, through SMTP or an email
API::

    from rational.mail import SMTP, Mailer

    mailer = Mailer(app, SMTP("smtp.example.com", username=USER, password=PASSWORD),
                    sender="Shop <hello@shop.example>", jobs=jobs)

    class Receipt(Component):
        order: Order

        def render(self):
            return Column(Heading("Thanks for your order"), Text(f"Total: {self.order.total}"), gap="md")

    await mailer.send(customer.email, "Your receipt", Receipt(order=order))

* Some email clients ignore stylesheets, and many ignore CSS variables, so each element's ``Style`` is written into
  its ``style`` attribute with the theme's (light) colors and sizes filled in. Hover and
  responsive variants are left out. ``Column`` and ``Row`` need no flexbox there: they are written as blocks and as a table,
  because Gmail shows a flex column as a row. A ``Grid`` is below each other where the client knows no grid. A string body is sent as it is (trusted HTML).
* A plain-text version is made from the HTML (paragraphs, lists, link addresses), or pass ``text=``.
* Backends: ``SMTP`` (``security="starttls"``, ``"tls"`` or ``"none"``), ``Resend(api_key)``,
  ``Postmark(server_token)``; ``Console()`` logs messages instead of sending them (development)
  and ``Memory()`` keeps them in ``.outbox`` (tests).
* With ``jobs=``, ``send`` queues the message and returns; delivery is retried up to five times.
  Without it, ``send`` waits for the server and raises if it fails. Emails sent by
  :class:`~rational.accounts.Accounts` never make the request wait, either way.
* Line breaks in addresses and subjects are refused, so a form value cannot add headers.
* ``headers={"X-Alert-Id": ...}`` adds custom headers — each a valid header name, one line, and
  not one the mailer writes itself (``From``, ``Subject``, ``Message-ID``, ...). All three backends
  carry them: SMTP through the message, Resend as a ``headers`` object, Postmark as a ``Headers`` list.
* ``unsubscribe="https://shop.example/unsub?token=..."`` writes the two headers of RFC 8058
  (``List-Unsubscribe`` and ``List-Unsubscribe-Post: List-Unsubscribe=One-Click``), which Gmail and
  Yahoo require of bulk senders and filter mail without. They fill (and win over) the same names in
  ``headers=``. The link the mail client posts to is a plain HTTP endpoint of yours —
  :meth:`~rational.App.endpoint` with ``csrf=False`` is what it is for (see :doc:`/services`).
