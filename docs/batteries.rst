Batteries: auth, payments, mail and more
========================================

The pieces most apps need, built in, with safe defaults. Some need an extra (``pip install "rational[...]"``):
``crypto`` for encryption, passkeys, Sign in with Apple and web push, ``twofactor`` for the two-factor QR code, ``db``
for data, the admin panel and the SQL stores, and ``redis`` for the Redis stores. Each has its own page:

.. toctree::
   :maxdepth: 1

   batteries/signing-in
   batteries/two-factor
   batteries/passkeys
   batteries/oauth
   batteries/accounts
   batteries/stripe
   batteries/secrets-and-cookies
   batteries/data
   batteries/admin
   batteries/diagrams
   batteries/sockets
   batteries/bots
   batteries/seo
   batteries/observability
   batteries/jobs
   batteries/email
   batteries/notifications

This page used to hold all of them. If you followed an old link, this is where each section went:

.. list-table::
   :header-rows: 1
   :widths: 45 55

   * - Old section
     - Now
   * - Signing people in; Sessions; API clients and JSON Web Tokens
     - :doc:`batteries/signing-in`
   * - Sign in with Google, GitHub or Microsoft; Sign in with Apple
     - :doc:`batteries/oauth`
   * - Password recovery, email verification and sign-in links
     - :doc:`batteries/accounts`
   * - Taking payments with Stripe
     - :doc:`batteries/stripe`
   * - Secrets; Cookies
     - :doc:`batteries/secrets-and-cookies`
   * - Data
     - :doc:`batteries/data`
   * - Live connections
     - :doc:`batteries/sockets`
   * - Keeping bots out
     - :doc:`batteries/bots`
   * - Search engines and link previews
     - :doc:`batteries/seo`
   * - Error reporting
     - :doc:`batteries/observability`
   * - Background jobs
     - :doc:`batteries/jobs`
   * - Email
     - :doc:`batteries/email`

To build a complete sign-in from these parts, follow :doc:`howto/signin`.
