An installable app
==================

:doc:`/pwa` turns the site into an app that people add to their home screen. It is an addition to ``app.py``
(:doc:`server`, :doc:`serverless`, :doc:`docker`) or to ``front.py`` (:doc:`static-and-api`): put the icons in a folder
``static`` and add these lines after ``app = App(...)``::

    from rational.pwa import Icon, Pwa

    app.static("/static", "static")
    Pwa(
        app,
        short_name="Guestbook",
        icons=[Icon("/static/icon-192.png", "192x192"), Icon("/static/icon-512.png", "512x512")],
    )

Then deploy as before. The host has to do three things:

.. list-table::
   :header-rows: 1
   :widths: 40 30 30

   * -
     - ``app.py``
     - ``front.py``
   * - **HTTPS**: browsers install nothing from ``http://``
     - every way in this guide has it
     - every way in this guide has it
   * - ``/sw.js`` **is not cached**, or visitors keep the old service worker
     - Rational Web sends the header
     - the host must (below)
   * - ``/manifest.webmanifest`` **has its media type**
     - Rational Web sends the header
     - the host must (below)

.. list-table:: Where that is done for the static pages
   :widths: 25 75

   * - AWS
     - ``aws/release-front.sh`` copies the two files again with their headers
   * - Azure
     - ``routes`` and ``mimeTypes`` in ``azure/staticwebapp.config.json``
   * - Google Cloud
     - ``headers`` in ``gcp/firebase.json``

The installed app needs the network like the site does. Without it, visitors see the offline page.

Check it
--------

Open the site in Chrome, then the developer tools, *Application*, *Manifest*: it lists what is missing before the app can
be installed. From a shell:

.. code-block:: console

   $ curl --head https://example.com/sw.js                  # cache-control: no-cache
   $ curl --head https://example.com/manifest.webmanifest   # content-type: application/manifest+json
