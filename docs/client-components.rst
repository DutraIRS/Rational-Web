Client components
=================

A normal component runs on the server: each click is a small request, and the server answers with
the changed HTML. That keeps logic, data and secrets in one place, and it is the right default.

A **client component** runs in the browser. Its Python code is compiled to JavaScript, so its event
handlers run on the spot, with no request at all. Use one for interactions that must feel instant or
work offline once loaded: toggles, tabs, sliders, filters over data already on the page, live form
feedback, a counter. When it needs data, it calls a service.

.. code-block:: python

   from rational import Button, ClientComponent, Row, State, Text


   class Counter(ClientComponent):
       start: int = 0
       count = State(0)

       def mount(self):
           self.count = self.start

       def increment(self):
           self.count += 1

       def render(self):
           return Row(Text(f"Count: {self.count}"), Button("+1", on_click=self.increment))

Use it anywhere, like any component: ``Counter(start=5)``.

How it works
------------

1. **The server renders it first.** The page arrives with real HTML: it shows, and search engines
   see it, before any script runs. The server also sends the component's props and state.
2. **The compiler translates it once.** The first time the component renders, its methods are compiled
   to a small JavaScript module, cached and served with long-lived caching.
3. **The browser takes over** ("hydrates" it): it loads the module, attaches the handlers and from then
   on re-renders the component itself whenever its state changes.

The same Python code produces both renders, and the browser's render is checked against the
server's in the test suite, value by value. When the server later re-renders the component that
*contains* a client component (because of a server event), the client component receives its new
props and keeps its own state.

What the code can do
--------------------

Props
   Annotated class attributes, as for every component. Their values must be JSON data. A prop can
   also be a function when a client component creates another one in the browser (a callback):
   ``Item(title=t, on_remove=self.remove)``. The component calls it with the arguments it likes, or uses it as an
   event handler (``on_click=self.on_remove``). Props are read-only; copy one into a ``State`` to change it.

State
   ``State(default)`` or ``State(factory=...)`` with JSON data, component scope only (``page`` and
   ``session`` scopes live on the server). Assign to update: ``self.items = [*self.items, item]``.
   Changing a list or dict in place is picked up when the handler returns, for the render; ``@watch``
   methods, as on the server, see only an assignment, so assign a new list when one should run.

Events
   ``on_click=self.method``, a ``lambda`` (``lambda item=item: self.remove(item)``) or ``js.*``
   operations, alone or in a list. An operation takes values of the render too
   (``on_click=js.set_locale(tag)`` in a loop over the languages), and so does ``self.run_js(...)``;
   only ``js.confirm``, ``js.optimistic``, ``js.set_attr``, ``js.toggle_attr`` and ``js.set_theme`` need
   constant arguments, because they are checked or arranged when the page is built. As on the server, ``on_input`` and ``on_change`` handlers receive
   the value, ``on_submit`` the form's fields as a dict, and a parameter annotated ``int``, ``float``,
   ``bool`` or ``str`` is converted. The pointer, hover, focus, key, scroll, touch and drag events of
   :doc:`events` work too. A handler that asks for their payload (``pointer: Pointer``) is given a
   dictionary, so it reads ``pointer["x"]``.

Lifecycle
   ``mount()`` runs where the instance is created: on the server for the first render, in the browser
   for instances that another client component creates later. ``hydrated()`` runs in the browser
   once the instance is interactive. Either may be ``async``.

Services
   ``await self.remote(Service.method, name=value)`` calls a ``@remote`` method and returns its JSON
   result. In the browser it is an HTTP request with the session's CSRF token; during the server's
   first render it calls the method directly. Failures arrive as :class:`~rational.RemoteError`::

      async def save(self):
          try:
              saved = await self.remote(Notes.add, text=self.draft)
          except RemoteError as e:
              self.error = e.message
              return
          self.notes = [*self.notes, saved]

Children
   ``self.children`` renders whatever the parent passed in. Server components passed in by a server
   parent stay server components, with their own server events, inside the client component.

Translations
   ``self.t("items", count=n)`` translates in the browser as on the server: the same catalogs, plural forms
   and fallbacks (see :ref:`client-translations`).

Sortable lists
   ``SortableList(...)`` in a client component's ``render()`` runs in the browser: dragging a row, its
   Move buttons and the keyboard need no server. Give it functions (``item_key=lambda t: t["id"]``,
   ``render_item=self.row``, ``on_reorder=self.reordered``); the rest is as in :doc:`more-components`.

Navigation and helpers
   ``self.navigate("/path")``, ``self.run_js(js.focus("#id"))``, ``self.touch()``, and
   ``await asyncio.sleep(seconds)``. Once the component has left the page, the method stops at its next
   ``sleep`` or ``self.remote()``, and no ``except`` clause catches that.

Styles
   ``style=`` takes a constant ``Style``, or a choice between constants:
   ``style=ACTIVE if self.on else None``. Every choice is compiled up front, so the browser never
   needs the server to style a new state.

The Python you can use
----------------------

Inside methods: assignments (including ``+=``, tuple unpacking, items and slices to read), ``if``,
``for``, ``while``, ``break``, ``continue``, ``try``/``except``/``finally``, ``raise``, ``assert``,
``del`` of items, ``return``, comprehensions, lambdas, f-strings with format specs, ``await``, and the
operators with Python's meaning: ``//`` and ``%`` round like Python, ``==`` compares lists and dicts by
value, an empty list is false, ``-1`` indexes from the end.

Built-ins: ``len``, ``str``, ``repr``, ``int``, ``float``, ``bool``, ``abs``, ``round``, ``min``,
``max``, ``sum``, ``range``, ``enumerate``, ``zip``, ``sorted``, ``reversed``, ``list``, ``tuple``,
``dict``, ``any``, ``all``, ``isinstance``, ``chr``, ``ord`` and ``print``. The common methods of
``str``, ``list`` and ``dict``, plus ``asyncio.sleep``, ``math.floor``/``ceil``/``sqrt``,
``time.time`` and ``random.random``/``randint``/``choice``. Module-level functions that you call are
compiled too; module-level constants are inlined.

Anything else is a compile error that names the file, the line and the reason, for example::

   rational.client.compiler.ClientCompileError: self.context is only available on the server, not in client code
     File "app/views/components/cart.py", line 31, in Cart.render
       return Text(self.context.user)

Differences from Python
~~~~~~~~~~~~~~~~~~~~~~~

JavaScript has one number type, so a few things cannot match exactly. They are deliberate and small:

* A float with no fractional part prints like an integer: ``f"{8 / 2}"`` shows ``4`` in the browser
  and ``4.0`` on the server. Give floats a format (``f"{price:.2f}"``, ``f"{ratio:g}"``) and both agree.
* Tuples become lists, so ``repr((1, 2))`` shows ``[1, 2]``.
* Dictionary keys are strings, as in JSON, and keys that are whole numbers (``"10"``) come first, in
  ascending order. Sort the keys, or use a list, where the order shows.
* ``&``, ``|``, ``^``, ``~``, ``<<`` and ``>>`` work on 32 bits: ``1 << 40`` is ``256``.
* ``//`` divides, then rounds down, so ``1 // 0.1`` is ``10`` where Python says ``9.0``.
* Floats from 0.000001 up to 1e21 print in full (``0.00001``, not ``1e-05``).
* ``isinstance(x, float)`` is false for whole numbers.

Reaching the browser
--------------------

Sometimes the browser itself is the point: drawing on a canvas, reading ``localStorage``, copying to
the clipboard, a chart or map library from npm. Three things in :mod:`rational.client` reach it.

**Elements, through a Ref.** Declare ``Ref()`` on the class, give it to an element with ``ref=``, and
``self.<name>.current`` is that element in the browser:

.. code-block:: python

   from rational import ClientComponent, State, h
   from rational.client import Ref


   class Sparkline(ClientComponent):
       points: list = []
       canvas = Ref()

       def hydrated(self):
           ctx = self.canvas.current.getContext("2d")
           ctx.strokeStyle = "teal"
           ctx.beginPath()
           for x, y in enumerate(self.points):
               ctx.lineTo(x * 4, 40 - y)
           ctx.stroke()

       def render(self):
           return h("canvas", ref=self.canvas, width=200, height=40)

``current`` is ``None`` on the server, and while no element has the ref; so it belongs in
``hydrated()``, event handlers and the methods they call. A component finds its own elements only, not
those of a client component inside it. What code changes on the element stays when the component
re-renders: an attribute it adds is kept (those ``render()`` sets are ``render()``'s), and an element
with no children in ``render()`` keeps the ones code put inside, so a library can fill it.

**The page's JavaScript, through browser.** ``browser`` is the page's global scope (``globalThis``)::

   from rational.client import browser, new

   browser.localStorage.setItem("theme", "dark")
   await browser.navigator.clipboard.writeText(self.link)
   browser.document.title = f"({self.unread}) Inbox"
   started = new(browser.Date)                     # new Date()

**Modules, from npm or your app.** Declare them at module level and load them where they are used:

.. code-block:: python

   from rational.client import js_module, npm

   confetti = npm("canvas-confetti@1.9.3")           # from https://esm.sh/, pinned to that version
   charts = js_module("/static/charts.js")           # a module file of your app


   class Celebrate(ClientComponent):
       async def party(self):
           lib = await confetti.load()
           lib.default(particleCount=150, spread=70)  # keywords become one options object

       def render(self):
           return Button("Celebrate", on_click=self.party)

``load()`` gives the module's exports (``lib.default`` is its default export) and loads it once per
page, the first time it is needed. ``npm()`` needs an exact version, so visitors run the code you
tested; ``npm(spec, cdn="https://cdn.jsdelivr.net/npm/")`` picks another CDN. The CDN's origin is added
to the page's Content-Security-Policy (``App(csp=True)``) when the component is compiled.

JavaScript values
~~~~~~~~~~~~~~~~~

What comes from ``browser``, an element, a module or ``new()`` is a JavaScript value, and so is a
variable it is assigned to, a loop variable over it, and a parameter annotated
``JSValue`` (``def resized(self, entries: JSValue)``, for a callback a library calls). Attributes,
items and calls on a JavaScript value are compiled as written, with JavaScript's meaning:
``text.length``, not ``len(text)``. Wrap a value in ``str()``, ``int()``, ``float()``, ``bool()`` or
``list()`` to get Python's again: ``name = str(browser.localStorage.getItem("name") or "")``. Python
values passed to JavaScript arrive as you would expect: lists as arrays, dicts as objects, methods and
lambdas as functions.

If a script calls such a method or lambda and it fails, the script gets the error, and the page gets an ``rw:error``
event, as when a button's method fails. A page can show it to the visitor (see :doc:`troubleshooting`).
``self.moved`` is the same function each time, so ``removeEventListener("scroll", self.moved)`` removes it.

On the server, where none of this exists, using ``browser``, ``load()`` or ``new()`` raises
:class:`~rational.client.BrowserOnlyError`, which names where it belongs.

What stays on the server
------------------------

A client component cannot use ``self.context``, the session, the database or server components
(other than as children it is given, and ``SortableList``, which has a version for the browser).
Everything private stays behind ``@remote`` services, which
check sign-in (``auth="required"``) and validate their inputs exactly as for any other caller.

Security
--------

The browser builds elements with DOM methods, never by parsing strings: text is text. A dict from a
service or a JSON column cannot be shown as it is, whatever it holds: rendering fails, so show its
fields, or ``str()`` of it. Tag names,
attribute names and event wiring are fixed at compile time; a URL attribute built from data
(``href=f"/items/{id}"``) is checked in the browser, and ``javascript:`` URLs are refused.
``unsafe_html()`` accepts constant markup only. Calls to services carry the session's CSRF token.
Code from ``browser``, ``npm()`` and ``js_module()`` runs with the page's full power, as any script
you add does: load modules you trust, at exact versions.

.. _component-scripts:

Deploying
---------

Nothing to build: the modules are compiled when the app first renders them, or when a browser asks for them. A page that
only has client components needs no server session, and ``python app.py --export site/`` exports it with its
scripts. On a static host, calls to ``@remote`` services need the API to be served somewhere.

The name of a component's script is a digest of its content (``/_rational/c/98c503a8e00d.js``), so a component that you
change gets a new name. A page that a browser or a CDN kept from before the deploy still asks for the old name. If that
script is gone, the page is loaded again, once, and its new HTML names the new scripts.

If the page is still the old one after that, a component without its script does not work, and one that another client
component creates stays empty. The browser's console names it and the script, and the document gets an ``rw:error`` event with
the code ``script_missing``. The page is not loaded again when the host does not answer, or answers with a 5xx error.

Visitors do not need that reload if the host keeps the scripts of earlier releases for as long as a page may be kept:

* ``--export`` deletes nothing. Write into the folder of the last release, and its scripts stay there.
* When you copy the files to the host, do not delete the old ones in ``_rational/c/``.
* Let the CDN drop its copies of the pages at every deploy.
