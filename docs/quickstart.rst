Quickstart
==========

Installation
------------

Rational Web needs Python 3.11 or newer.

.. code-block:: console

   $ python -m pip install rational            # core
   $ python -m pip install "rational[db]"      # + SQLAlchemy / aiosqlite

Want a ready-made project layout instead of a single file? ``rational new mysite`` creates
``mysite/`` with an app, a page, a test and a README, and ``cd mysite && python app.py --dev`` runs it.

Your first app
--------------

Create ``app.py``:

.. literalinclude:: previews/quickstart.py
   :caption: app.py

Run it in development mode:

.. code-block:: console

   $ python app.py --dev

Open http://127.0.0.1:8000. You see this page (here it is only a picture of it, without the server that would
answer what you type):

.. live:: previews/quickstart.py

Edit the file and save: the server restarts and the
browser reloads by itself, keeping the page's state (here, the name it greets). Errors show the failing line of *your*
code and, for common mistakes, a hint.

What just happened
------------------

1. ``GET /`` created a ``Home`` page, rendered it to HTML on the server and compiled
   only the CSS it uses.
2. Because the page has an event handler, the response also carries a small manifest
   and ``runtime.js`` (≈22 KiB gzipped). Static pages get neither.
3. Typing sends the (debounced) value to ``set_name`` over HTTP. The value is
   validated against the ``str`` annotation, ``name`` changes, and only the components
   that read ``name`` are re-rendered and patched into the page.

Next steps
----------

**Next:** the :doc:`tutorial/index`. It builds a guestbook step by step, from one file to a tested,
deployed project, and it is the way into the guide pages below. The :doc:`index` shows the whole path.

Or jump to a guide page:

* :doc:`components` — props, state, identity and events.
* :doc:`styling` — ``Style``, themes and responsive design.
* :doc:`themes` and :doc:`gallery` — what every theme and every component looks like.
* :doc:`services` — server operations, the JSON API and databases.
* :doc:`running` — development, production and deployment options.
* The ``examples/`` directory: ``hello``, ``counter``, ``todos`` (multi-user CRUD) and
  ``dashboard`` (responsive, no stylesheet of its own).
