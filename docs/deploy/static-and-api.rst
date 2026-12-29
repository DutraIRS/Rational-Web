Static pages and an API
=======================

The pages are files, written once per release and served by a content delivery network near the visitor. A small
server answers ``/api`` only. Both have **one address**, so the browser needs no CORS setting:

.. code-block:: text

   https://example.com/        → files
   https://example.com/api/... → api.py

A static page has no server behind its buttons. What is interactive is a :class:`~rational.ClientComponent`, whose
Python is compiled to JavaScript, and it calls the service through ``self.remote``:

.. literalinclude:: code/front.py
   :pyobject: Book
   :caption: front.py

.. literalinclude:: code/api.py
   :lines: 3-
   :caption: api.py

``python front.py --dev`` runs both parts on your computer, and ``python front.py --export site/`` writes the files.
:doc:`/client-components` says what the browser can run, and "Static export" in :doc:`/running` what an export
contains.

The visitors have no session here. For pages that need one, take :doc:`one server <server>`.

A browser may still have a page from before a deploy, and that page asks for the component scripts of its own release. If they
are gone, it is loaded again, once (:ref:`component-scripts`). The AWS script below keeps the old scripts, so there it is not
needed. Azure Static Web Apps and Firebase replace all files at every deploy: to keep the old scripts there too, export into the
``site/`` of the last release.

.. note::

   The API sees the address of the delivery network, not the visitor's, so visitors who come through the same place
   share one ``@limit``. Make the limit generous, or set one in the network (AWS WAF, for example).

AWS
---

A private S3 bucket holds the files. CloudFront serves them and passes ``/api`` on to the API, which runs like
:doc:`one server <server>` under another name:

.. code-block:: console

   $ bash aws/data.sh
   $ bash aws/server.sh
   $ SERVICE=guestbook-api PROGRAM=api.py bash aws/release.sh
   $ bash aws/front.sh guestbook-api.ecs.us-east-1.on.aws
   $ bash aws/release-front.sh

.. literalinclude:: code/aws/front.sh
   :language: bash
   :caption: aws/front.sh, once

.. literalinclude:: code/aws/index.js
   :language: javascript
   :caption: aws/index.js

.. literalinclude:: code/aws/release-front.sh
   :language: bash
   :caption: aws/release-front.sh, for every version

* The last line of ``front.sh`` is the site's address.
* An address without a file gets S3's 403 answer. CloudFront could show ``404.html`` instead, but it would then replace
  the API's error messages too.
* The API can still be reached at its own address.

Azure
-----

Static Web Apps serves the files and passes ``/api`` on to the container app:

.. code-block:: console

   $ bash azure/data.sh
   $ bash azure/server.sh
   $ SERVICE=guestbook-api PROGRAM=api.py bash azure/release.sh
   $ bash azure/front.sh
   $ bash azure/release-front.sh

.. literalinclude:: code/azure/front.sh
   :language: bash
   :caption: azure/front.sh, once

.. literalinclude:: code/azure/release-front.sh
   :language: bash
   :caption: azure/release-front.sh, for every version

.. literalinclude:: code/azure/staticwebapp.config.json
   :language: json
   :caption: azure/staticwebapp.config.json

* Linking a container app needs the *Standard* plan.
* An answer of the API can take 45 seconds at most.
* Once linked, the API answers only through the site.

Google Cloud
------------

Firebase Hosting serves the files and passes ``/api`` on to Cloud Run. If you never used Firebase, first open
https://console.firebase.google.com once and accept its terms.

.. code-block:: console

   $ bash gcp/data.sh
   $ bash gcp/server.sh
   $ SERVICE=guestbook-api PROGRAM=api.py bash gcp/release.sh
   $ npx firebase-tools login
   $ bash gcp/front.sh
   $ bash gcp/release-front.sh

.. literalinclude:: code/gcp/front.sh
   :language: bash
   :caption: gcp/front.sh, once

.. literalinclude:: code/gcp/release-front.sh
   :language: bash
   :caption: gcp/release-front.sh, for every version

.. literalinclude:: code/gcp/firebase.json
   :language: json
   :caption: gcp/firebase.json

* An answer of the API can take 60 seconds at most.
* Firebase removes every cookie but one named ``__session`` before it calls the API.
* The API can still be reached at its own address.
