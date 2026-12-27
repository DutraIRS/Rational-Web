3. State, events and forms
==========================

Visitors should be able to sign the guestbook and like messages:

.. literalinclude:: steps/step3.py
   :caption: guestbook.py

The page now has a form, and a heart on each card:

.. live:: steps/step3.py

Try it in your own browser: the previews in these docs have no server behind them, so nothing counts the hearts here.

State
-----

``hearts = State(0)`` declares reactive state. Every ``EntryCard`` instance has its own
count. When ``like()`` assigns a new value, Rational re-renders the components that *read*
that state (here, just that card) and patches the page in place.

``entries = State(factory=list)`` gives each page view its own list. Use ``factory=`` for
mutable defaults, so instances never share a list.

Events
------

``on_click=self.like`` passes a method. It runs **on the server**: the browser only knows an
opaque handler id, never your method's name. Rational adds a ~22 KiB (gzipped) script to pages that
have handlers and wires everything up for you.

Clicks are one of many events: typing, keys, focus, pointer movement, scrolling, touch and drag and drop
work the same way, and a handler can ask for a typed payload. They are listed on :doc:`../events`.

Only ``State`` changes redraw. If a handler changes data kept outside a ``State`` — a fresh
database read in a plain attribute — call ``self.refresh()`` after assigning, or the page keeps
showing the old picture (``--dev`` warns about it in the terminal).

Forms and validation
--------------------

``on_submit=self.sign`` receives the form's fields. Because the parameter is annotated with
the Pydantic model ``SignForm``, the data is validated **before** your handler runs. Try a name
longer than 40 characters: the error appears under the right field, and ``sign()`` is never
called with bad data. (An empty form does not even leave the browser: ``required=True`` makes the
browser ask for the missing fields first. The server checks again anyway, because a request can
come from anywhere, not only from your form.)

``key=f"form-{len(self.entries)}"`` gives the form a new identity after each signature. A form
with a new key is a fresh form, so the fields are cleared.

Why the entries have ids
------------------------

New entries are inserted at the top, so positions shift. With ``key=e.id``, identity follows
the entry, not its position, and the card you liked keeps its hearts when others move.

Next: :doc:`04-styling`.
