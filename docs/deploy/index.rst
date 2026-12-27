Deploying to AWS, Azure and Google Cloud
========================================

This guide puts one small app, a guestbook with a PostgreSQL database, online in five ways on three clouds. Every
step is a short script that you can read, change and run, on your computer or in GitHub Actions.

Which way
---------

.. list-table::
   :header-rows: 1
   :widths: 20 45 35

   * - Way
     - Take it when
     - What to know
   * - :doc:`One server <server>`
     - you want everything Rational Web does: events, live updates, background tasks. **Start here.**
     - at least one instance always runs, and is paid for
   * - :doc:`Serverless <serverless>`
     - visitors come seldom, or in bursts, and nothing should run in between
     - the first visit after a pause waits for a start; live updates are limited
   * - :doc:`Static pages and an API <static-and-api>`
     - most pages are the same for everyone, and should come from a content delivery network (CDN)
     - no server-side events: what is interactive runs in the browser and calls the API
   * - :doc:`Installable app (PWA) <pwa>`
     - people should add the app to their home screen
     - an addition to any of the other ways, not a way of its own
   * - :doc:`Docker on a machine <docker>`
     - you want one bill, one machine, and nothing that belongs to one cloud
     - you keep the machine up to date and make the backups

.. list-table:: What each way uses
   :header-rows: 1
   :widths: 19 27 27 27

   * -
     - AWS
     - Azure
     - Google Cloud
   * - One server
     - Amazon ECS Express Mode
     - Container Apps
     - Cloud Run
   * - Serverless
     - AWS Lambda
     - Container Apps, no minimum
     - Cloud Run, no minimum
   * - Static pages and an API
     - S3 and CloudFront; ECS
     - Static Web Apps; Container Apps
     - Firebase Hosting; Cloud Run
   * - Docker on a machine
     - EC2
     - Virtual Machines
     - Compute Engine
   * - PostgreSQL
     - RDS
     - Database for PostgreSQL
     - Cloud SQL
   * - Redis
     - ElastiCache
     - Managed Redis
     - Memorystore
   * - Secrets
     - Secrets Manager
     - Key Vault
     - Secret Manager

Two more pages belong to all of them: :doc:`data`, with MongoDB, and :doc:`ci-cd`.

The app
-------

The files are in `docs/deploy/code <https://github.com/DutraIRS/Rational-Web/tree/main/docs/deploy/code>`_ of the
repository. Copy that folder, or use its scripts on your own app: they need an ``app.py``, a ``Dockerfile``, a
``requirements.txt`` and a ``migrations`` folder (:ref:`migrations`).

.. code-block:: text

   guestbook.py       the table and the service, used by the three programs below
   app.py             one server: pages, events and API
   api.py             the API alone
   front.py           the pages as static files, which call the API
   migrations/        how the tables came to be
   Dockerfile         the image of app.py and api.py
   compose.yaml       everything on one machine
   aws/ azure/ gcp/   the scripts
   workflows/         the same for GitHub Actions

``app.py`` reads its database and Redis from the environment. With Redis, sessions, open pages and rate limits
survive a deploy and are shared by all instances:

.. literalinclude:: code/app.py
   :start-at: REDIS_URL =
   :end-at: app.service(Guestbook)

.. literalinclude:: code/Dockerfile
   :language: dockerfile
   :caption: Dockerfile

What you need
-------------

* A shell with ``bash``, ``git``, ``openssl`` and Docker: Linux, macOS, or WSL on Windows.
* The command line program of your cloud, signed in: AWS CLI 2.32.2 or newer (``aws sso login`` or
  ``aws configure``), Azure CLI 2.87 or newer (``az login``), or the gcloud CLI (``gcloud auth login`` and ``gcloud config set project``).
* For the static pages also Python, with ``pip install -r requirements.txt``, and on Azure and Google Cloud Node.js 22
  or newer.
* The project in a git repository with one commit: an image is named after the commit it was built from.

The first lines of ``aws/settings.sh``, ``azure/settings.sh`` and ``gcp/settings.sh`` hold the region and the names.
On Azure, change ``NAME``: it must be unused in all of Azure.

A script marked *Once* does not continue where it stopped: a second run ends at the first thing that exists already.
Run the lines that are left by hand, or delete what it made and start again.

.. warning::

   What these scripts make costs money from the moment it exists until you delete it, also when nobody visits.
   :ref:`deploy-delete` says how. Look up the prices for your region first.

What every deployment needs
---------------------------

**A secret key.** ``RATIONAL_SECRET_KEY`` signs and encrypts cookies and tokens. It is made once, kept in the cloud's secret store,
and the same for all instances.

**The proxy's address.** In every way above, a proxy of the cloud takes the visitor's request and passes it on. The app
believes what the proxy says about the visitor (``X-Forwarded-For``, ``X-Forwarded-Proto``) only if its address is
in ``FORWARDED_ALLOW_IPS``. On AWS that is the range of your network. Azure and Google do not document the address of
their proxies, so the scripts name every network that is not on the internet: the proxy is in one of them, and a
visitor never is. (Networks need uvicorn 0.31 or newer, which ``requirements.txt`` asks for.) Do not write ``*``: with it, a visitor can choose the address that the app sees, and so get around
``@limit``.

.. _deploy-check-address:

Check it after the first deploy: open the site and look at the server's log. The line of your visit must begin with
*your* address:

.. code-block:: text

   INFO:     203.0.113.9:0 - "GET / HTTP/1.1" 200 OK

If it is another address, it is the proxy's, and the setting is wrong: all visitors share one rate limit, and
cookies are sent without ``Secure``. Add that address to the setting.

**Migrations before the new version.** Each release script runs ``rational db upgrade app.py`` once, in the cloud, and
stops if it fails, so the old version stays online. For a moment the old version works with the new tables: remove a
column one release after the code stopped using it.

**One instance, or Redis.** The scripts allow one instance. Before you raise the maximum, read
:doc:`/howto/workers`: the guestbook is ready for it, but live updates between instances also need a ``bus``.

**A health check.** ``/_rational/ready`` answers 200 once the database and Redis do, so a version that cannot reach
them gets no visitors (:doc:`/health-and-metrics`). This holds on Amazon ECS, Cloud Run and the machine. The scripts
for Azure and AWS Lambda do not ask it, so there such a version does get visitors.

What was tested
---------------

* The guestbook, its API, its static pages and its Azure function are tested with every change of Rational Web, and
  so is the machine: the Compose stack is sent over SSH, started, visited and released again.
* The scripts for AWS, Azure and Google Cloud were **not run on a real account**. Their commands were
  checked against the clouds' own command line programs (December 2026), which know every option, but not whether your
  account may do it. Read a script before you run it, and `tell us
  <https://github.com/DutraIRS/Rational-Web/issues>`_ what did not work.

.. _deploy-delete:

Delete everything
-----------------

These commands delete the database too, and nothing brings it back:

* **Azure**: ``az group delete --name guestbook``. The key vault can still be restored for 90 days, and its name is
  taken for as long.
* **Google Cloud**: ``gcloud projects delete PROJECT``, if the project holds nothing else.
* **AWS** has no such command. Delete, in the console, what is named ``guestbook``: the ECS services, the Lambda
  function, the CloudFront distribution and the S3 bucket, the RDS instance, the ElastiCache group, the EC2 instance
  and its Elastic IP address, the secrets, the ECR repository, the log group, the roles and the security groups.

.. toctree::
   :hidden:

   server
   serverless
   static-and-api
   pwa
   docker
   data
   ci-cd
