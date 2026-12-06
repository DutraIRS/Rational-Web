More components
===============

Radio group, date picker, combobox and data grid. Each is labelled, takes ``help=``, ``error=``,
``style=`` and ``**attrs`` like ``Input``, and is styled by every theme in light and dark. Values the
component did not offer are refused on the server with a field error, and the handler does not run. The
words the components write themselves follow the visitor's language once your catalog translates them
(the ``rw.choice.*``, ``rw.text.*`` and ``rw.grid.*`` keys in :doc:`i18n`).

RadioGroup
----------

Native radio buttons in a ``fieldset`` (WAI-ARIA *Radio Group*; the browser provides Tab and arrow keys)::

   RadioGroup("Plan", [("free", "Free"), ("pro", "Pro")], bind=self.bind("plan"), direction="horizontal")

``on_change`` receives the chosen value. A forged value is refused.

DatePicker
----------

The browser's own date input, with typed ``min`` and ``max``. There is no custom calendar::

   DatePicker("Start", value=self.start, min=date(2026, 1, 1), on_change=self.set_start)

``on_change`` receives a ``datetime.date`` (or ``None``); a malformed date or one outside ``min``/``max`` is
refused. It runs on the ``input`` event, debounced.

Combobox
--------

An editable combobox with list autocomplete (WAI-ARIA *Combobox*). A static list is filtered in the browser::

   Combobox("City", [("ber", "Berlin"), ("par", "Paris")], bind=self.bind("city"))

To load options as the user types, pass ``on_search``. It receives the text (debounced); put the matches in
state and pass them back as ``options``. At most ``max_options`` are shown and can be chosen::

   Combobox("Place", self.found, on_search=self.search, on_change=self.pick)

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
