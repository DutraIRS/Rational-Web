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

* Email clients ignore stylesheets and CSS variables, so each element's ``Style`` is written into
  its ``style`` attribute with the theme's (light) colors and sizes filled in. Hover and
  responsive variants are left out. A string body is sent as it is (trusted HTML).
* A plain-text version is made from the HTML (paragraphs, lists, link addresses), or pass ``text=``.
* Backends: ``SMTP`` (``security="starttls"``, ``"tls"`` or ``"none"``), ``Resend(api_key)``,
  ``Postmark(server_token)``; ``Console()`` logs messages instead of sending them (development)
  and ``Memory()`` keeps them in ``.outbox`` (tests).
* With ``jobs=``, ``send`` queues the message and returns; delivery is retried up to five times.
  Without it, ``send`` waits for the server and raises if it fails. Emails sent by
  :class:`~rational.accounts.Accounts` never make the request wait, either way.
* Line breaks in addresses and subjects are refused, so a form value cannot add headers.
