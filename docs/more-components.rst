More components
===============

Radio group, date picker, combobox, data grid, long lists and lists to put in order. Each is styled by every theme in
light and dark, and the form fields take ``help=``, ``error=``, ``style=`` and ``**attrs`` like ``Input``. Values the
component did not offer are refused on the server with a field error, and the handler does not run. Most of the words
the components write themselves follow the visitor's language once your catalog translates them (the ``rw.choice.*``,
``rw.text.*``, ``rw.grid.*`` and ``rw.sortable.*`` keys in :doc:`i18n`); the errors of ``DatePicker`` and the result
count of ``Combobox`` are in English. The :doc:`gallery` shows how all of them look.

RadioGroup
----------

Native radio buttons in a ``fieldset`` (WAI-ARIA *Radio Group*; the browser provides Tab and arrow keys)::

   RadioGroup("Plan", [("free", "Free"), ("pro", "Pro")], bind=self.bind("plan"), direction="horizontal")

``on_change`` receives the chosen value. A forged value is refused. Its sibling ``CheckboxGroup``
takes any number of the options::

   CheckboxGroup("Opportunity types", [("postdoc", "Postdoc"), ("grant", "Grant"), ("visit", "Visit")],
                 value=["grant"], columns=2)

A submit sends the ticked values as a list (``[]`` when none is ticked), so the handler's model takes
``list[str]``; ``on_change`` receives the whole list as it changes, and ``bind=`` stores a list. Every
value the server receives is checked against the options, and a forged one is refused the same way.
``columns=n`` lays the options out in ``n`` equal columns (one on mobile), ``direction="horizontal"``
puts them on one row, and ``required=True`` asks the browser for at least one ticked box. A single
``Checkbox`` takes ``value=`` for what its form sends when it is ticked.

DatePicker
----------

The browser's own date input, with typed ``min`` and ``max``. There is no custom calendar::

   DatePicker("Start", value=self.start, min=date(2026, 1, 1), on_change=self.set_start)

``on_change`` receives a ``datetime.date`` (or ``None``); a malformed date or one outside ``min``/``max`` is
refused. It runs on the ``input`` event, debounced.

A date sent with a form is the model's to check: give the field the type ``datetime.date`` and its limits.

Combobox
--------

An editable combobox with list autocomplete (WAI-ARIA *Combobox*). A static list is filtered in the browser::

   Combobox("City", [("ber", "Berlin"), ("par", "Paris")], bind=self.bind("city"))

To load options as the user types, pass ``on_search``. It receives the text (debounced); put the matches in
state and pass them back as ``options``. At most ``max_options`` are shown and can be chosen::

   Combobox("Place", self.found, on_search=self.search, on_change=self.pick)

.. _offered-choices:

Choices in a form
-----------------

A form is checked too. Before its handler runs, each value sent for a ``Select``, ``RadioGroup``,
``CheckboxGroup`` or ``Combobox`` must be one that the page last showed there; otherwise the field gets the
error "Choose one of the listed options." So a visitor who edits the request cannot pick a plan that the page did
not offer. Three things are left to the model of your handler:

* a field that was not sent at all, as with a radio group where nothing is chosen;
* a ``Combobox`` with ``allow_custom=True`` or ``on_search=``, which can hold other text;
* a control you write yourself with ``h("select", ...)`` or ``h("input", type="radio")``.

If a script of your own adds options in the browser, the server does not know them. Pass ``any_value=True`` (to a
``Combobox``, ``allow_custom=True``) to turn the check off for that control, and validate the value yourself. A
``ModelForm`` leaves the check to its model, which lists the same choices and names every wrong field at once.

DataGrid
--------

A table of one page of rows that the server loaded, with sortable columns, paging, optional selection and a
loading state. Nothing is sorted or sliced in the browser. ``grid_view`` makes a sort and page that came from
a URL safe (only declared sortable columns, a bounded page size), and ``GridView.order_by`` feeds
``Repository.page``::

   COLUMNS = [GridColumn("name", "Name", sortable=True), GridColumn("email", "Email")]
   view = grid_view(COLUMNS, page=self.page, sort=self.sort, default_sort="name")
   paged = await notes.page(page=view.page, size=view.page_size, order_by=view.order_by(Note))
   DataGrid(COLUMNS, paged.items, caption="Notes", total=paged.total, page=view.page,
            page_size=view.page_size, sort=view.sort_text, on_sort=self.sort_by, on_page=self.go_to)

The grid writes a few words itself: the summary of the rows shown ("Rows 1 to 10 of 47, page 1 of 5"), the
Previous and Next buttons, the labels of the selection boxes, "Loading…", and "Nothing to show" for an
empty table unless you pass ``empty=``.

VirtualList
-----------

A list of thousands of rows that keeps only the rows in view in the page, and a screenful more on each side.
Every row is ``row_height`` pixels tall, so the server knows where each one goes without measuring. The rows
come from a list, or from a function that loads one window at a time, such as a query with an offset and a
limit::

   VirtualList(rows=self.lines, render_row=Text, row_height=24, label="Log")

   async def people_between(self, start, stop):
       return await people.find(order_by=Person.name, offset=start, limit=stop - start)

   VirtualList(count=await people.count(), load=self.people_between, render_row=self.person, row_height=48, label="People")

The list is a box ``height`` pixels tall (400 by default) that scrolls with the mouse, touch and the keyboard.
As it scrolls, the browser reports where it is, at most every 0.1 s, and the server sends the rows now in view.
The scrollbar has the whole list's length all along. Screen readers hear a list named ``label`` with ``count``
items, each with its position.

A list taller than about 16 million pixels (``count`` × ``row_height``) is refused, because browsers stop
an element growing near there. Page through rows that many with a ``DataGrid``.

SortableList
------------

A list the visitor puts in order. ``items`` are the rows in their current order, ``item_key`` gives each
one a key (a text, different for every row), and ``render_item`` shows it. When a row moves,
``on_reorder`` is given every key in the new order. The list does not reorder itself: save the order, and
the page renders the rows again::

   class Tasks(Page):
       order = State(factory=lambda: ["write", "test", "ship"])

       def reordered(self, keys):
           self.order = keys

       def render(self):
           return SortableList(items=self.order, item_key=str, render_item=Text,
                               on_reorder=self.reordered, label="Tasks")

There are three ways to move a row:

* With the mouse, drop a row on another and it takes that row's place.
* With the keyboard, focus a row, pick it up with Space, choose a place with the arrow keys and drop it with
  Space (see :doc:`events`).
* Every row also has a Move up and a Move down button, which is the way on a touch screen. The focus stays
  on the button as its row moves, so pressing it again moves the row one more place.

The buttons are named after their row, "Move Cherry up", with ``item_label(item)`` if you pass it, and
otherwise with the row's position ("Move item 2 up"), followed by what the row shows when a screen reader reads it.
Some screen readers keep the arrow keys for themselves while they read a page (NVDA does), so for who uses one, the
buttons are the way to move a row. The key the browser says was dropped is checked against the list's keys, so a forged drop,
or a card from another list on the page, changes nothing. Two items with the same key are refused with a
``ValueError``.

In a :doc:`client component <client-components>`, the same ``SortableList(...)`` runs in the browser: a move
calls ``on_reorder`` there, with no request. Pass functions it can call in the browser, lambdas or the
component's methods, rather than ``str`` or ``Text``::

   class Tasks(ClientComponent):
       tasks = State(factory=list)  # {"id": ..., "text": ...}

       def reordered(self, keys: list):
           by_id = {task["id"]: task for task in self.tasks}
           self.tasks = [by_id[key] for key in keys]

       def render(self):
           return SortableList(items=self.tasks, item_key=lambda task: task["id"],
                               render_item=lambda task: Text(task["text"]),
                               on_reorder=self.reordered, label="Tasks")
