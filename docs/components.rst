Components, state and events
============================

Pages and components
--------------------

A :class:`~rational.Component` renders a subtree; a :class:`~rational.Page` is a
component registered at a URL. ``render()`` returns primitives (``Text``, ``Button``,
``Row`` …), other components, strings, lists, or ``None``.

.. code-block:: python

   class Greeting(Component):
       name: str                 # a required prop
       excited: bool = False     # an optional prop

       def render(self):
           return Text(f"Hello, {self.name}{'!' if self.excited else '.'}")

   Greeting(name="Ada", excited=True)

* Annotated class attributes are **props**: constructor keywords, checked for missing or
  unknown names. Their values are not validated at runtime; annotations support static typing.
* A subclass that only sets the value (``excited = True``) gives an inherited prop another default. A function needs the
  annotation again, because without it Python sees a method.
* Positional arguments become ``self.children``.
* ``key=`` gives a stable identity among siblings; ``style=`` merges into the root element.

Path parameters are props too, validated against their annotation:

.. code-block:: python

   @app.page("/users/{user_id}")
   class UserPage(Page):
       user_id: int          # "/users/abc" -> 404

The HTML document around a page is set by attributes that are *not* props: ``title``,
``description``, ``lang`` (``<html lang>``, default: the request's locale), ``dir``
(``"rtl"`` for Arabic, Hebrew, Persian or Urdu), ``favicon`` (``False``: no icon link),
``head_start`` (trusted markup right after ``<meta charset>``, such as a CSP ``<meta>``) and
``head_end`` (trusted markup closing ``<head>``, after Rational's and the app's stylesheets, so a
page's own CSS wins). ``root_style`` is a ``Style`` for ``<html>`` itself, over the app's (:ref:`root-style`).
``image``, ``canonical``, ``noindex``, ``alternates``, ``structured_data``, ``og_type``, ``published_time`` and
``modified_time`` feed search engines and link previews (see :doc:`batteries/seo`). A ``{lang}``
path parameter sets ``lang``.

A page answers ``GET``, and ``HEAD`` with the same status and headers. For a ``HEAD`` it renders, but keeps no page view
and starts no session.

The HTTP response is set the same way: ``status`` (``404`` or ``410`` for missing or removed
content, the page still rendering), ``cache_control`` (``"public, max-age=3600"``; the default is
``no-cache``) and ``etag`` (the browser gets ``304 Not Modified`` when its copy matches). A page
with event handlers is always ``no-store``, because it carries a page id and CSRF token
for one visitor, and a response that sets a cookie is never cached for others. Without a
``cache_control`` of its own, a page answered to someone who sent a cookie or an ``Authorization`` header is
``private, no-cache``, because it may show who they are; so is a page with ``auth=``, whatever it declares. A page with only
client components can be cached: when it sets ``cache_control`` it leaves the visitor's CSRF
token out, and the first ``@remote`` call that needs one fetches it from ``/_rational/csrf``. Set them on the class, or in ``mount()`` when they come from the page's
data, so one class can serve many pages:

.. code-block:: python

   @app.page("/{language}/docs/{slug}.html")
   class Doc(Page):
       language: str
       slug: str

       def mount(self):
           self.doc = load_doc(self.language, self.slug)
           self.title = self.doc.title
           self.lang = self.language
           self.dir = "rtl" if self.language == "ar" else None

Lifecycle
---------

``mount()``
    Called once before the first render of an instance; may be ``async``. Load data here.
``render()``
    Called on every (re)render; may be ``async``. Must not change state.
``unmount()``
    Called when the instance leaves the tree.

One ``Page`` instance exists per page view. Its components live on the server until
the view expires (30 minutes idle by default).

State
-----

.. code-block:: python

   class Counter(Component):
       count = State(0)                       # per instance
       items = State(factory=list)            # fresh list per instance
       theme = State("light", scope="page")   # shared by instances on one page view
       cart = State(0, scope="session")       # shared across the browser session's tabs
       q = State("", query="q")               # kept in the URL: /search?q=...

Reading a ``State`` during ``render()`` records a dependency. Assigning a *different*
value marks every dependent component for re-render after the event. In-place mutation
is not detected: reassign (``self.items = [*self.items, x]``) or call
``self.touch("items")``.

``query="name"`` keeps a ``str``, ``int``, ``float`` or ``bool`` state in the page's URL, for
search and filter pages that people share, bookmark and reload. The page starts from the query
string (a value that does not convert to the default's type is ignored), each change replaces the
URL without adding a history entry, and the default value leaves the parameter out. It works in
server components; a client component reports it as unsupported.

After a deploy, a page restored from its snapshot keeps only state that still fits the new code:
a renamed, removed or retyped ``State``, or another component at the same place, makes the
browser load the page afresh instead of showing old values in new code.

Derived state, reactions and binding
------------------------------------

``@computed`` turns a method into a value read like an attribute. It is cached until any state or
props on the page, or the session's data, change, and whoever reads it re-renders when the state it
was computed from changes::

    @computed
    def total(self) -> int:
        return sum(item.price for item in self.items)

``@watch("name", ...)`` runs a method after those ``State`` attributes change, before the page
re-renders. It receives ``(new, old)`` (or just ``new``, or nothing), may be async, and changes made
in one handler are batched into one call. Values set in ``mount()`` are the starting point, not changes::

    @watch("query")
    async def search(self, new: str) -> None:
        self.results = await self.use(SearchService).find(new)

``bind=self.bind("name")`` ties a form control to a ``State`` attribute both ways: the control shows
the value, and what the user enters is converted to the attribute's type (``int``, ``float``,
``bool``, ``str``) and stored. Input that is not valid yet is ignored. ``Input``, ``Textarea``,
``Select``, ``Checkbox`` and the pickers of :doc:`more-components` accept it::

    Input("Age", type="number", bind=self.bind("age"))

``self.provide(key, value)`` (in ``mount()`` or ``render()``) makes a value available to every
component inside this one, which read it with ``self.inject(key, default)``. To share changing data,
provide a component or an object with ``State``.

All of these work the same in :doc:`client components <client-components>`, except
``provide``/``inject`` (pass props there).

Identity
--------

A component's identity is its position: ``parent/ClassName:index``, or
``parent/ClassName#key`` with ``key=``. When the parent re-renders, an instance with the
same identity and class is **reused** — its state survives and its props are refreshed.
Always pass ``key=`` for items in lists or conditional branches, as you would in React.

Give elements one too when a list's rows hold handlers or fields: ``h("li", ..., key=str(todo.id))``. The browser
then moves the row instead of rewriting it, so the focus and the text typed in it stay with it.

.. _handler-identity:

Which row a click reaches
~~~~~~~~~~~~~~~~~~~~~~~~~

A click can be on its way while the page is drawn again: a double click, or a push at the same moment. It runs the
function it was sent for, on the row it was sent for, or nothing. In the last case the page is refreshed and
the browser says "This part of the page changed; it has been refreshed". A click never reaches the row or the
button that took its place.

The row is known by its ``key=`` or, without one, by what its handler captured::

   Button("Delete", on_click=lambda todo=todo: self.delete(todo))       # todo.id, or todo["id"]
   Button("Delete", on_click=partial(self.delete, todo.id))             # a parameter named id or ..._id
   Button("Delete", on_click=lambda name=name: self.delete(name))       # the text itself

The rest of what a handler captured may change in the meantime: with
``lambda text=self.text: self.add(text)``, a click that was sent before the last key press adds the new text.

Two things say nothing about the row: its number (``lambda i=i: self.delete(i)``), and a plain object (not a dict, a
dataclass or a Pydantic model) without an ``id`` or ``pk`` attribute. Then a click can reach the row that moved there.
``--dev`` warns when such a list changes, and names the component and the handler. Pass ``key=``.

Events
------

Pass a callable as ``on_click``, ``on_input``, ``on_change``, ``on_submit``,
``on_keydown``, ``on_enter`` or ``on_blur``, or as one of the pointer, hover, focus, key, scroll,
touch and drag events of :doc:`events`. Handlers run **on the server**, may be
``async``, and take zero or one argument whose annotation drives validation:

.. code-block:: python

   def increment(self): ...                     # no payload
   def set_age(self, value: int): ...           # input/change value, validated as int
   def save(self, form: SignupForm): ...        # submit: a Pydantic model
   def moved(self, pointer: Pointer): ...       # where the pointer is (see Events)
   def raw(self, event: Event): ...             # name, value, key, form, data

Invalid input never reaches the handler: the browser receives the errors and shows them
next to the matching fields (``aria-invalid`` + the field's error slot). For rules a type
can't express, raise ``FieldError("field", "message")`` from the handler or a service: the
message appears under that field in the same way.

Lambdas are fine and capture values **server-side** — the browser only ever sees an
opaque handler id::

   Button("Delete", on_click=lambda: self.delete(todo.id))

A form sent twice with the same values before the first answer arrives (a double click on "Pay") is sent once.
An element that is ``disabled`` keeps no handler, so a forged request cannot call it.

After a handler you can also call ``self.navigate("/path")`` or ``self.run_js(js.focus("#x"))``.

Forms from a model
------------------

``ModelForm(Model, on_submit=...)`` builds the whole form from a Pydantic model, so the fields,
labels, constraints and validation come from one place::

   class Signup(BaseModel):
       username: str = Field(min_length=3, max_length=20, description="Public name")
       email: str
       password: str = Field(min_length=8)
       age: int = Field(ge=18)
       newsletter: bool = False
       role: Role = Role.guest          # an Enum or Literal of strings: radio buttons up to four, else a select

   def join(self, data: Signup): ...    # validated before it runs
   ModelForm(Signup, on_submit=self.join, submit_label="Join")

``Field(title=, description=)`` set the label and help text; ``min_length``, ``max_length``, ``ge``
and ``le`` become HTML attributes (the server still validates). Names containing ``password`` or
``email`` get the right input type, and a password is never echoed back. Use
``json_schema_extra={"widget": "textarea"}`` (or ``"email"``, ``"url"``, ``"tel"``, ``"date"``…) to choose a
control. ``values=`` takes a dict or model instance to pre-fill an edit form, ``errors=`` shows
server-side messages, and ``exclude=`` drops fields, from the form and from what a request may set: the
model keeps its default for them. An optional number, date or choice left blank is ``None``. A ``bool`` with a
default starts as the default says, and is ``False`` when the visitor unticks it. For anything custom, compose
``Form`` with ``Input``, ``Select`` and friends instead. There, give the model's ``bool`` fields the default
``False``: a browser sends nothing for an unticked checkbox, so a default of ``True`` would win.

Browser-local operations
------------------------

For purely visual interactions there is a closed set of declarative operations that run
in the browser without a round trip::

   Button("Menu", on_click=js.toggle_class("open", target="#menu"))
   Button("Dark", on_click=js.set_theme("dark"))

Operations can be combined with a server handler. ``js.confirm()`` asks first and cancels
everything after it, including the server event, if the user declines::

   Button("Delete", on_click=[js.confirm("Delete this post?"), self.delete])

``js.optimistic(*ops)`` makes a change visible before the server answers. The operations run at
once; the server's patches then replace them (the server is always the source of truth). If the event
fails, or the network does, and the server did not re-render the enclosing component, that
component is restored to how it looked before::

   Button("Like", on_click=[js.optimistic(js.add_class("liked")), self.like])

The full set. Most take an optional ``target`` selector (default: the element itself;
``closest:<selector>`` searches ancestors); ``focus``, ``scroll_to`` and ``open_dialog`` need one,
and ``confirm``, ``optimistic`` and the theme and locale operations take none:

* classes and attributes: ``toggle_class``, ``add_class``, ``remove_class``, ``set_attr``, ``toggle_attr``
* visibility: ``show``, ``hide``, ``toggle`` (the ``hidden`` attribute) and ``remove``
* content: ``set_text``, ``set_value`` (fires ``input``), ``copy`` (clipboard), ``scroll_to``
* dialogs: ``open_dialog`` and ``close_dialog`` (a native ``<dialog>``, closing the nearest one by default)
* ``focus``, ``confirm``, ``optimistic``, ``set_theme``, ``toggle_theme``, ``set_locale``

For logic that runs in the browser, write a :doc:`client component <client-components>`. The server
only patches what changed, so a client-side
change survives re-renders that don't touch the same attribute, text or list of children; if the server does change
it (or replaces the element), the server wins.

What a visitor typed, ticked or chose survives in the same way, and so does a section they opened: a message
pushed to the page does not empty a half-filled form. A field takes the server's value when that value is
another one than before, or when the update answers the field's own event or its form's submit.

Dialogs, tabs, tables and toasts
--------------------------------

These run in the browser with no round trip, built on the operations above and on native
elements (``<dialog>``, ``role=tab``)::

   Button("Delete…", on_click=js.open_dialog("#confirm"))
   Modal(Text("Really?"), Button("Yes", on_click=self.delete), id="confirm", title="Delete")

   Tabs([("Profile", ProfileForm()), ("Billing", BillingForm())], id="settings")

   Table(["Name", "Role"], [["Ada", "Admin"], ["Linus", Badge("Guest")]], empty="No users")

   Toasts(Toast("Saved", tone="success"))

   Menu("Actions", MenuItem("Rename", on_click=self.rename), MenuItem("Docs", href="/docs"), id="actions")

``Menu`` and ``Tabs`` follow the WAI-ARIA patterns. Tabs use a roving ``tabindex`` and
Left/Right/Home/End. A menu opens with Enter, Space or the arrow keys, moves with
arrows/Home/End, and closes with Escape (focus returns to its button), Tab or an outside click.

``Modal`` gets focus trapping, a backdrop and Escape from the browser. ``Tabs`` renders every
panel and shows the selected one; a server re-render that adds or removes tabs resets the selection.
Toasts are dismissed in the browser; render them from state to show one on demand. ``id`` values
must be unique on the page and CSS-safe.

``RadioGroup``, ``DatePicker``, ``Combobox`` and ``DataGrid`` are described in :doc:`more-components`.
``ModelForm`` uses ``RadioGroup`` for a ``Literal`` or ``Enum`` of up to four strings that cannot be ``None``, and
``DatePicker`` for a ``date`` field.

Error boundaries
----------------

A component that raises while it renders makes the whole page an error. Wrap a part of the page that may
fail in ``ErrorBoundary``, and only that part is replaced, by ``fallback``::

   ErrorBoundary(SalesChart(data=self.sales), fallback=Text("The chart is unavailable."))

   ErrorBoundary(Feed(), fallback=lambda error, retry: Button("Try again", on_click=retry))

* It catches errors from the first render and from later ones, when a component inside changes state and
  renders again; the rest of the page keeps working. The nearest boundary catches, and a fallback that fails
  goes to the next boundary out.
* ``fallback`` is anything a component may render, or a function ``fallback(error, retry)``. ``retry()``
  renders the children again, all of them with fresh state.
* Without a ``fallback``, a short message says that this part of the page could not be shown, translated
  like the framework's other messages (``rw.boundary.failed``); in debug mode the exception follows it.
* The exception is logged with the component and path it came from, and ``on_error(error)`` is called
  if given, to report it elsewhere.
* ``Redirect``, ``NotFound``, ``Forbidden`` and ``Unauthorized`` pass through: they answer the request on
  purpose. Errors in event handlers are not render errors and reach the browser as before.

Escape hatches
--------------

* ``h(tag, *children, **attrs)`` builds any element (``class_=``, ``aria_label=`` …).
* ``unsafe_html(markup)`` inserts trusted HTML verbatim.
* ``app.fastapi`` is the underlying FastAPI application for custom routes and middleware.
