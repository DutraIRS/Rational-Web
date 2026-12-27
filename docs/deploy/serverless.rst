Serverless
==========

Nothing runs, and little is paid, while nobody visits. The first visit after a pause waits until an instance has
started.

An instance can stop between two clicks, and with it everything in its memory. Interactive pages work all the same,
because ``app.py`` keeps sessions and open pages in Redis (``session_store`` and ``page_snapshots``). Redis and
PostgreSQL themselves are servers that run, and cost money, all the time.

.. list-table::
   :header-rows: 1
   :widths: 40 20 20 20

   * -
     - AWS Lambda
     - Container Apps, no minimum
     - Cloud Run, no minimum
   * - Pages, events, API
     - yes
     - yes
     - yes
   * - Live updates (background tasks, ``Suspense``, ``live_session``)
     - no
     - up to five minutes after the last request
     - while a page is open
   * - Requests at once in one instance
     - 1
     - many
     - many
   * - Longest request
     - 30 s in this script
     - 240 s
     - 1 hour in this script

An open live connection keeps a Cloud Run instance running. Container Apps counts new requests only, so it may stop an
instance on which pages have only listened for five minutes.

AWS
---

The same image, plus AWS's `Lambda Web Adapter <https://github.com/aws/aws-lambda-web-adapter>`_, which turns each
call of the function into a request to the app:

.. literalinclude:: code/aws/Dockerfile.lambda
   :language: dockerfile
   :caption: aws/Dockerfile.lambda

.. code-block:: console

   $ bash aws/data.sh
   $ bash aws/server.sh
   $ bash aws/release-lambda.sh

.. literalinclude:: code/aws/release-lambda.sh
   :language: bash
   :caption: aws/release-lambda.sh

* ``SERVERLESS=1`` makes ``guestbook.py`` open a database connection for each use and close it again. An environment
  that Lambda has frozen would keep it. With many visitors at once, put RDS Proxy in front of the database.
* The function is in your network, to reach the database. From there it has **no way to the internet**: signing in
  with Google, Stripe or an email service need a NAT gateway.
* A function in a network cannot stream its answer, so leave the live updates off (:doc:`/serverless`).
* An answer can be 6 MB at most.
* The secrets are copied into the function when it is made. After you change one, change it there too.

Azure
-----

The same scripts as for :doc:`one server <server>`, with no minimum of instances:

.. code-block:: console

   $ bash azure/data.sh
   $ bash azure/server.sh
   $ INSTANCES=0 bash azure/release.sh

``INSTANCES`` counts when the app is made. Later: ``az containerapp update --resource-group guestbook --name guestbook
--min-replicas 0``.

**Azure Functions** can run the app too, but with less: an answer is sent only when it is complete, there is no
WebSocket, and the function does not tell the app who asks, so all visitors share each ``@limit``. Copy these two files
next to ``app.py`` and add ``azure-functions`` to ``requirements.txt``:

.. literalinclude:: code/azure/function_app.py
   :caption: function_app.py

.. literalinclude:: code/azure/host.json
   :language: json
   :caption: host.json

.. code-block:: console

   $ source azure/settings.sh     # for $NAME
   $ az storage account create --resource-group guestbook --name $NAME --location westeurope
   $ az functionapp create --resource-group guestbook --name $NAME --storage-account $NAME \
         --flexconsumption-location westeurope --runtime python --runtime-version 3.13
   $ az functionapp config appsettings set --resource-group guestbook --name $NAME \
         --settings SERVERLESS=1 RATIONAL_SECRET_KEY=... DATABASE_URL=... REDIS_URL=...
   $ func azure functionapp publish $NAME

``func`` is the program `Azure Functions Core Tools
<https://learn.microsoft.com/azure/azure-functions/functions-run-local>`_. It does not migrate the database:
``azure/release.sh`` shows how a job does.

Google Cloud
------------

The same scripts as for :doc:`one server <server>`, with no minimum of instances:

.. code-block:: console

   $ bash gcp/data.sh
   $ bash gcp/server.sh
   $ INSTANCES=0 bash gcp/release.sh

With ``INSTANCES=0`` the script also passes ``--cpu-throttling``: the processor is there only while a request is open.
Work that must go on after the answer belongs in a job (:doc:`/batteries/jobs`) with a worker of its own.
