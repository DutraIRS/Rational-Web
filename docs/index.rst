Rational Web
============

*Trying to make web development less irrational.*

Rational Web is a Python-first, object-oriented web framework. Pages, components, services
and models are Python objects; HTML, CSS and JavaScript become implementation details behind
one consistent, typed, inspectable API. It is built on FastAPI, Pydantic and
(optionally) SQLAlchemy.

.. code-block:: python

   from rational import App, Button, Column, Component, Page, State, Text

   app = App()


   class Counter(Component):
       count = State(0)

       def increment(self):
           self.count += 1

       def render(self):
           return Column(Text(f"Count: {self.count}"), Button("Increment", on_click=self.increment))


   @app.page("/")
   class Home(Page):
       def render(self):
           return Counter()


   if __name__ == "__main__":
       app.run()   # python app.py --dev   |   python app.py --prod

* **Server-rendered first.** Every page is real HTML before any script runs. Static pages ship no
  JavaScript at all (unless you turn on client-side navigation or ``Pwa``); interactive pages load a ~22 KiB (gzipped)
  runtime, and pages with client components ~13 KiB more.
* **Explicit boundaries.** Event handlers run on the server; only ``@remote`` methods form an
  HTTP API, documented in Swagger UI. Nothing is callable from the browser by accident.
* **Typed boundaries.** Path parameters, event payloads and API bodies are validated from your
  annotations. Component prop annotations support static typing; runtime checks cover required
  and unexpected prop names.
* **Styles as values.** ``Style`` objects compile to hashed, deduplicated CSS with themes,
  breakpoints and container queries.
* **Secure by default.** Escaping, CSRF, session-bound events, validated payloads.

Where to start
--------------

There is one path through these docs. Follow it in this order:

1. :doc:`quickstart`: install Rational Web and run a first page, in five minutes.
2. :doc:`tutorial/index`: build a guestbook in eight steps, from one file to a tested, deployed project.
3. The **Guide**: one page for each part of the framework, such as :doc:`components`, :doc:`events`,
   :doc:`styling`, :doc:`services` and :doc:`running`. Read the ones you need, when you need them.
4. The **Reference**: every argument of ``App`` (:doc:`app`), every command and flag (:doc:`cli`), the
   generated :doc:`api`, and :doc:`upgrading` when a new release comes out.

Side doors, for when the path does not fit you:

* Coming from React, Vue or a Django-style stack: :doc:`crash-course-fullstack` maps what you
  know onto Rational Web in ten minutes.
* You know Python but are new to web development: :doc:`crash-course-beginner` teaches the four
  concepts you need, in Python terms.
* You want to see it first: :doc:`themes` and :doc:`gallery` show every theme and every component that has a
  look, with the code.
* You learn from finished programs: :doc:`examples/index` has ten complete applications, from a CV site to a
  marketplace, explained file by file.
* You have one task or one error: the :doc:`How-to guides <howto/signin>` and :doc:`troubleshooting`.

.. toctree::
   :maxdepth: 2
   :caption: Learn

   quickstart
   crash-course-fullstack
   crash-course-beginner
   tutorial/index
   examples/index

.. toctree::
   :maxdepth: 2
   :caption: Guide

   how-it-works
   components
   events
   more-components
   client-components
   styling
   themes
   gallery
   accessibility
   services
   batteries
   projects
   running
   health-and-metrics
   caching
   content
   pwa
   uploads
   serverless
   concurrency
   i18n
   security
   roles
   testing

.. toctree::
   :maxdepth: 2
   :caption: Deploy

   deploy/index

.. toctree::
   :maxdepth: 2
   :caption: How-to guides

   howto/signin
   howto/routing
   howto/proxy
   howto/workers
   howto/mongodb
   howto/kafka
   howto/graphql
   troubleshooting

.. toctree::
   :maxdepth: 2
   :caption: Background

   design
   benchmarks

.. toctree::
   :maxdepth: 2
   :caption: Reference

   app
   cli
   api
   stability
   upgrading
