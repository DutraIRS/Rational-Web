Events
======

An ``on_<event>=`` argument connects what a visitor does to a function of yours. The function runs on the
server, may be ``async``, and takes at most one argument. The argument's annotation says what it is given:
the value of a field, a form, or a typed payload such as :class:`~rational.eventdata.Pointer`. Without an argument,
the handler is given nothing. :doc:`components` covers the basics (clicks, fields, forms); this page covers
the rest of the events.

The events
----------

.. list-table::
   :header-rows: 1
   :widths: 34 36 30

   * - Event
     - When
     - The handler may ask for
   * - ``on_click``
     - A click, a tap, or Enter on a button
     - :class:`~rational.eventdata.Pointer`
   * - ``on_input``, ``on_change``
     - A field changes (``on_input`` as the visitor types)
     - The value
   * - ``on_submit``
     - A form is sent
     - The form, as a Pydantic model
   * - ``on_keydown``, ``on_keyup``, ``on_enter``
     - A key goes down or up; Enter is pressed
     - :class:`~rational.eventdata.KeyPress`, or the field's value
   * - ``on_focus``, ``on_blur``
     - Focus moves into or out of the element (or into one of its fields)
     - The value
   * - ``on_hover``
     - A mouse or pen pointer comes over the element, or leaves it
     - ``True`` or ``False``
   * - ``on_pointerdown``, ``on_pointerup``, ``on_pointermove``, ``on_pointercancel``
     - A mouse button, pen or finger goes down, comes up, moves, or is taken over by the browser
     - :class:`~rational.eventdata.Pointer`
   * - ``on_pointerenter``, ``on_pointerleave``
     - The pointer comes over the element, or leaves it
     - :class:`~rational.eventdata.Pointer`
   * - ``on_scroll``
     - The element is scrolled
     - :class:`~rational.eventdata.Scroll`
   * - ``on_touchstart``, ``on_touchmove``, ``on_touchend``, ``on_touchcancel``
     - Fingers touch the screen, move, or lift
     - :class:`~rational.eventdata.Touch`
   * - ``on_dragstart``, ``on_dragover``, ``on_drop``, ``on_dragend``
     - Something is dragged, held over a drop target, dropped, or let go
     - :class:`~rational.eventdata.Drag`
   * - ``on_upload``
     - A file was chosen in a ``FileInput`` (see :doc:`uploads`)
     - :class:`~rational.storage.UploadedFile`

Only ``State`` changes redraw. A handler that changes data kept outside ``State`` — a fresh
database read assigned to a plain attribute — leaves the page with the old picture, silently.
Assign the new data and call ``self.refresh()`` to draw the component again, or keep the data in
a ``State``. In ``--dev``, the terminal names the handler and the attributes when this happens.

Typed payloads
--------------

Annotate the argument with the payload's class and the handler gets the numbers the browser reported:

.. code-block:: python

   from rational import Component, KeyPress, Pointer, h

   class Pad(Component):
       def pressed(self, pointer: Pointer):
           print(pointer.offset_x, pointer.offset_y, pointer.button, pointer.pointer_type)

       def released(self, key: KeyPress):
           if key.key == "Escape" and not key.shift:
               ...

       def render(self):
           return h("div", on_pointerdown=self.pressed, on_keyup=self.released, tabindex=0)

Coordinates are CSS pixels: ``x`` and ``y`` from the corner of the browser window, ``offset_x`` and ``offset_y``
from the corner of the element with the handler, which is ``width`` by ``height``. Every payload but
``Scroll`` carries the modifier keys (``ctrl``, ``alt``, ``shift``, ``meta``). The fields of each class are in the
:ref:`reference <api-events>`.

What the browser sends is untrusted, like any input: every field has a type and a bound, and a payload that
breaks one never reaches the handler. A handler that asks for another event's payload (a ``Scroll`` from
``on_click``) is a ``TypeError`` when the page renders, not a surprise later. To see everything the browser
sent, as dictionaries, ask for an :class:`~rational.events.Event` instead.

Events that come in streams
---------------------------

A moving pointer fires dozens of events a second, and so does scrolling. ``on_pointermove``, ``on_scroll``,
``on_touchmove`` and ``on_dragover`` are therefore sent at most every 0.1 s. The newest value is never lost:
when the pointer stops, the last position arrives. With the other events of a page, that stays well inside
the server's limit of events per visitor (``Limits(event_burst=40, event_rate=20)`` by default).

``@throttle(seconds)`` sets another pace for one handler:

.. code-block:: python

   from rational import throttle

   class Map(Component):
       @throttle(0.5)
       def panned(self, pointer: Pointer): ...

Decorate the function in the class, as above, not a bound method (``throttle(0.5)(self.panned)`` fails).
``@throttle`` on a handler of an event that does not come in a stream is a ``TypeError`` when the page
renders. A pace faster than the default sends more requests: raise ``Limits.event_rate`` with it, or the
visitor's events are refused.

Hover, focus and the pointer
----------------------------

``on_hover`` is given ``True`` when the pointer comes over the element and ``False`` when it leaves. It is
for a mouse or a pen: a finger leaves nothing to hover over, so touch screens never send it, and neither do
keyboards. Nothing should be reachable *only* by hovering; give the same thing to ``on_focus`` as well.

``on_pointerenter`` and ``on_pointerleave`` are the same moments with a :class:`~rational.eventdata.Pointer`.
Each element hears only about itself: a handler on a list is not called for every row the pointer crosses.

``on_focus`` and ``on_blur`` do hear about the element's fields: a handler on a form is called each time
focus comes to one of its fields or leaves one.

The pointer events cover the mouse, pens and fingers alike (``pointer_type`` says which), so one handler
serves every device. ``on_pointercancel`` means the browser took the pointer over, to scroll the page say;
no ``on_pointerup`` follows.

Scrolling
---------

``on_scroll`` is for an element that scrolls (``overflow: auto``), not for the page as a whole. The
handler is given a :class:`~rational.eventdata.Scroll`: how far the element is scrolled (``top``, ``left``), how much
it holds (``content_height``, ``content_width``) and how much it shows (``view_height``, ``view_width``).
The note in the example below uses them to say how much of it has been read.

Touch
-----

A :class:`~rational.eventdata.Touch` has the fingers still on the screen (``touches``) and the ones that touched, moved
or lifted in this event (``changed``). A finger keeps its ``id`` while it is down.

The browser keeps scrolling and zooming while your handler runs, because the page cannot stop it in time.
For drawing or dragging with a finger, tell the browser beforehand that the element is not for scrolling,
with the CSS ``touch-action: none`` (``Style(raw={"touch-action": "none"})``).

Drag and drop
-------------

``drag="id"`` lets the visitor pick an element up, and an element with ``on_drop`` is a place to drop it.
The handler is given a :class:`~rational.eventdata.Drag`, whose ``item`` is the ``id`` of what was dropped:

.. literalinclude:: howto/code/events.py
   :language: python

Each card says which card it is with ``drag=key``, and each column takes it with its own ``dropped``
function. A ``def`` inside ``column()`` rather than a ``lambda``, because a lambda cannot annotate its
argument, and without the annotation it would not be given the ``Drag``.

The four events, in order:

``on_dragstart``
   On the element picked up.
``on_dragover``
   On a drop target, while the drag is over it (in a stream, every 0.1 s).
``on_drop``
   On the drop target it was dropped on.
``on_dragend``
   On the element picked up, once it is let go, with ``dropped`` saying whether it landed on a drop target.

``item`` comes from the browser, so it is untrusted: a visitor can send any text. Check it before you act on
it, as the board does (``drag.item in self.where``). It is ``None`` when what was dropped is not an element
with ``drag=``: a file from the desktop, or text selected on the page. ``drag=None`` leaves an element
where it is, so a list can write ``drag=row.id if row.movable else None``.

The keyboard
~~~~~~~~~~~~

An element with ``drag=`` can be focused, and the keys move it as the mouse does:

* **Space** or **Enter** picks it up.
* The **arrow keys** go through the drop targets, in the order they appear in the page.
* **Space** or **Enter** drops it there.
* **Escape** puts it back, and so does moving the focus away (**Tab**).

The same four events arrive, with ``keyboard=True``. A screen reader announces each step: what was picked
up, which drop target is chosen and its place among them ("Done, 3 of 3"), and where it was dropped. The
names are each element's ``aria-label``, or else its text. The sentences are in the visitor's language
once your catalog translates the ``rw.browser.drag_*`` keys (see :doc:`i18n`).

How it looks
~~~~~~~~~~~~

The runtime marks the drag in the page, for CSS:

``[data-rw-drag]``
   Every element that can be dragged. The theme gives it an open hand for a cursor.
``[data-rw-dragging]``
   The element being dragged. The theme dims it.
``[data-rw-drop-over]``
   The drop target the drag is over, or the one chosen with the keys. The theme draws a dashed outline
   around it, which is how someone moving with the keyboard sees where the item would land.

Your own stylesheet can change all three, for example
``[data-rw-drop-over] { background: var(--rw-color-surface-alt); }``.

Touch screens
~~~~~~~~~~~~~

Mobile browsers start a drag only after a long press, and not all of them do. Where moving things matters
on a phone, offer another way as well: buttons ("Move to Done"), or the touch events above.

In client components
--------------------

:doc:`client-components` get all of these events except ``on_upload``, handled in the browser with no request. A
handler that asks for a payload is given a dictionary, not an object, so it reads ``pointer["x"]``. The pointer,
scroll, touch and drag events always give it; ``on_click`` and the key events give it when the argument is annotated
(``key: KeyPress``) and the value otherwise:

.. code-block:: python

   from rational import Drag, Pointer, State, h
   from rational.client import ClientComponent

   class Sketch(ClientComponent):
       where = State("")

       def pressed(self, pointer: Pointer):
           self.where = f"{pointer['offset_x']}, {pointer['offset_y']}"

       def dropped(self, drag: Drag):
           self.where = f"dropped {drag['item']}"

       def render(self):
           return h("div", self.where, on_pointerdown=self.pressed, on_drop=self.dropped)

Testing
-------

:class:`~rational.testing.PageView` finds the element that handles an event by its name (``aria-label``,
else its text) and sends the event with the payload you give, as the browser would:

.. code-block:: python

   from rational.testing import TestClient

   def test_a_card_moves_to_done():
       board = TestClient(app).open("/")
       done = board.find("Done", "drop")
       board.fire(done.get("data-rw-on-drop"), {"data": {"x": 0, "y": 0, "item": "docs"}})
       assert "Write the docs" in board.dom.find_all("section", aria_label="Done")[0].text

The payload goes in ``data``, with the fields of the event's class; ``x`` and ``y`` are required for the
pointer and drag events. A payload that breaks a bound fails as it would from a browser.
