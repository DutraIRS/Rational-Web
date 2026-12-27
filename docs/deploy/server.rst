One server
==========

One program answers everything: pages, events, live updates and the API. It runs as a container in a service
that restarts it, gives it an HTTPS address and replaces it without a pause. Nothing of Rational Web is missing here.

Every cloud takes the same steps:

#. ``data.sh``, once: the database, Redis and the secrets (:doc:`data`). It takes some minutes.
#. ``server.sh``, once: a place for the image, and who may read it.
#. ``release.sh``, for every version: build, migrate, replace.

AWS
---

Amazon ECS in *Express Mode* runs the container on Fargate and makes the load balancer, the certificate and the
address. (App Runner, which did the same, takes no new customers since April 2026.)

.. code-block:: console

   $ bash aws/data.sh
   $ bash aws/server.sh
   $ bash aws/release.sh

.. literalinclude:: code/aws/server.sh
   :language: bash
   :caption: aws/server.sh

.. literalinclude:: code/aws/release.sh
   :language: bash
   :caption: aws/release.sh

.. literalinclude:: code/aws/migrate.sh
   :language: bash
   :caption: aws/migrate.sh

* The app is at ``https://guestbook.ecs.us-east-1.on.aws``.
* ``FORWARDED_ALLOW_IPS`` is the range of the default network, where the load balancer is.
* The load balancer closes a connection that is quiet for 60 seconds. ``app.run(timeout_keep_alive=75)`` keeps the
  server from closing it first, and Rational Web's live updates send a sign of life more often.
* A new version gets a small share of the visitors first. ECS goes back to the old one if too many answers are errors,
  and it counts 4xx answers too.

Azure
-----

Azure Container Apps runs the container and makes the certificate and the address.

.. code-block:: console

   $ bash azure/data.sh
   $ bash azure/server.sh
   $ bash azure/release.sh

.. literalinclude:: code/azure/server.sh
   :language: bash
   :caption: azure/server.sh

.. literalinclude:: code/azure/release.sh
   :language: bash
   :caption: azure/release.sh

* The last line that ``release.sh`` prints is the app's address.
* ``--min-replicas 1`` keeps one instance running, and sticky sessions bring a visitor back to the same one when there
  are more.
* The log, for :ref:`the check of the address <deploy-check-address>`: ``az containerapp logs show --resource-group
  guestbook --name guestbook``.
* The proxy closes a connection after 240 quiet seconds.

Google Cloud
------------

Cloud Run runs the container and makes the certificate and the address.

.. code-block:: console

   $ bash gcp/data.sh
   $ bash gcp/server.sh
   $ bash gcp/release.sh

.. literalinclude:: code/gcp/server.sh
   :language: bash
   :caption: gcp/server.sh

.. literalinclude:: code/gcp/release.sh
   :language: bash
   :caption: gcp/release.sh

* ``gcloud`` prints the app's address at the end.
* ``--no-cpu-throttling`` gives the app its processor also between requests, which background tasks need.
* ``--timeout 3600`` lets a live connection stay open for an hour, the longest that Cloud Run allows. The browser opens
  the next one by itself.
* Cloud Run stops an instance 10 seconds after asking it to. A request that takes longer is cut off.
* The log, for :ref:`the check of the address <deploy-check-address>`: ``gcloud run services logs read guestbook
  --region us-central1``.

Your own domain
---------------

No setting of the app changes. The cloud makes the certificate, once a DNS record shows that the domain is yours.

* **AWS**: ask for a certificate (``aws acm request-certificate``), add it to the HTTPS listener of the load balancer
  that Express Mode made, add your domain to the listener's rule, and point the domain at the load balancer.
* **Azure**: ``az containerapp hostname add``, then ``az containerapp hostname bind``. The first says which records it
  needs.
* **Google Cloud**: a load balancer in front of Cloud Run. The shorter way, ``gcloud beta run domain-mappings create``,
  is a preview that Google does not recommend for production.

For static pages, add the domain to the CloudFront distribution (its certificate must be in the region
``us-east-1``), to the Static Web App (``az staticwebapp hostname set``) or, in the console, to Firebase Hosting.
