Installable apps (PWA)
======================

``Pwa`` makes an app installable: browsers offer to add it to the home screen or the desktop, and it then
opens in its own window, like a native app. When the network is down, a page that is opened shows an offline
page in the visitor's language instead of the browser's error:

.. code-block:: python

   from rational import App
   from rational.pwa import Icon, Pwa

   app = App(title="Notes")
   app.static("/static", "static")
   Pwa(
       app,
       short_name="Notes",
       icons=[Icon("/static/icon-192.png", "192x192"), Icon("/static/icon-512.png", "512x512")],
   )

Every page then links ``/manifest.webmanifest``, gives the browser its theme colour and registers the
service worker, ``/sw.js``. Chrome offers to install an app only with a 192 and a 512 pixel icon; an
icon with ``purpose="maskable"`` has room around its drawing, and Android crops it to its own shape.

Options
-------

* ``name`` is shown when the app is installed (default: the app's ``title``), ``short_name`` under its icon,
  and ``description`` in the install dialog of some browsers.
* ``theme_color`` colours the window's title bar, and ``background_color`` the screen shown while the app
  starts. Both default to the theme's background; with ``theme_mode="system"``, the title bar follows the
  visitor's light or dark mode, as the page does.
* ``start_url`` is the page the installed app opens on (default ``/``), and ``display`` how much of the
  browser it keeps: ``"standalone"`` (its own window), ``"fullscreen"``, ``"minimal-ui"`` or ``"browser"``.
* ``precache`` lists more files to keep on the device, such as an image the offline page shows. Give URLs
  that change with the file (``/static/offline.svg?v=2``): the worker keeps each until the list changes.

Every URL is a path on the app's own site. The manifest and the worker give them relative to the site's root,
so the app works behind a proxy under a sub-path (``--root-path``) and in a static export.

What is kept on the device
--------------------------

The service worker keeps only the offline page, its stylesheet and the files in ``precache``. Pages, events,
update streams and ``@remote`` calls always go to the server, so:

* nothing personal is stored in the browser's cache, even on a shared computer;
* a new version of the app is seen as soon as it is deployed, with no stale pages to clear;
* without a connection, only the offline page is available. A page is server-driven: its events need the
  server.

``/sw.js`` is sent with ``Cache-Control: no-cache``, so the browser finds a new version of the worker on the
next visit. Its cache is named after what it keeps, and an older version's cache is deleted when the new
worker takes over.

The offline page says "You are offline", with a link to try again (the framework messages ``rw.pwa.offline``
and ``rw.pwa.retry``, see :doc:`i18n`). It is saved when the worker is installed, in the language of that
visit.

Notes
-----

* Service workers run only on ``https://`` sites and on ``localhost``.
* With ``App(csp=True)`` nothing needs adding: the registration script carries the page's nonce, and the
  manifest and the worker come from the app's own origin.
* A static export (``python app.py --export dist``) writes the manifest, the worker and the offline page with
  the pages.
* To remove the worker from a browser while developing, use the browser's developer tools (Application,
  then Service workers, in Chrome).
* :doc:`deploy/pwa` says what a static host must send with these files, and how AWS, Azure and Google Cloud do it.
