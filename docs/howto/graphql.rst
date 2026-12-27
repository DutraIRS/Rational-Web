Add a GraphQL API
=================

``@remote`` methods already give your app a typed JSON API with documentation. Add GraphQL if clients should choose
their own fields, or already speak it. The library `Strawberry <https://strawberry.rocks>`_ builds the schema from
Python types, and one endpoint answers the calls.

.. code-block:: console

   $ pip install strawberry-graphql

.. literalinclude:: code/graphql_api.py
   :caption: graphql_api.py

.. code-block:: console

   $ python graphql_api.py --dev
   $ curl http://127.0.0.1:8000/graphql --json '{"query": "{ books(author: \"Ada\") { title } }"}'
   {"data":{"books":[{"title":"Notes on the Analytical Engine"}]}}

* **Rules stay in the service.** The page and both GraphQL types call ``Library``, so a check that you add there holds
  for all.
* **The context** is Rational's own: ``info.context.user`` is the signed-in visitor (:doc:`signin`).
* **Other sites cannot use a visitor's session.** The endpoint keeps the usual CSRF check: a call that sends cookies
  must have the header ``X-RW-CSRF``, with the value that ``/_rational/csrf`` returns. A program that sends no cookies
  needs no header.
* **Expensive questions.** ``QueryDepthLimiter`` refuses a query that nests deeper than 8 levels. Give lists a maximum
  length too, and the endpoint a ``@limit``.
* **Errors** come back with status 200 in ``errors``, as GraphQL clients expect. They hold the exception's message, so
  raise only errors that visitors may read, or replace the messages before you answer.
* **Subscriptions** need a WebSocket, which this endpoint is not. For live pages, use :doc:`events between pages
  </concurrency>`.
