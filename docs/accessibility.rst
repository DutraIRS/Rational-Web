Accessibility
=============

The built-in components aim at `WCAG 2.2 <https://www.w3.org/TR/WCAG22/>`_, level AA. This page says what they do for
you, what is left to you, and what has been tested.

What you get
------------

* **Names and descriptions.** Every control has a label, visible unless you pass ``hide_label=True``, and its help and
  error text are tied to it. ``Image`` needs an ``alt`` and ``DataGrid`` a ``caption``.
* **The keyboard.** Everything that can be clicked can be reached with :kbd:`Tab`, and shows that it has the focus.
  Tabs, menus and radio groups are one stop each; the arrow keys move inside them. ``Modal`` keeps the focus and
  gives it back when it closes, and a ``SortableList`` item can be picked up and moved with the keys.
* **What changed.** After a refused form, the focus goes to the first field with an error. ``Toasts``, the summary of a
  ``DataGrid`` and field errors are read out when they change. After client-side navigation, the focus goes to the new
  page's content.
* **Contrast.** Text in every theme, light and dark, is at least 4.5:1 against what it stands on (disabled
  controls are fainter, which WCAG allows).
* **The visitor's settings.** Themes follow the system's dark mode, stand still for *reduced motion*, and keep
  their states visible in *forced colors* (the contrast themes of Windows).

What is left to you
-------------------

* **Headings that skip no level**: one ``Heading(..., level=1)`` for the page, then 2, then 3. The title of a ``Card`` is
  level 3; right under the page's heading, write ``Card(title="Orders", title_level=2)``.
* **One** ``Main`` **per page**, and an ``aria_label`` on each ``Nav`` if there are several.
* **Rows that may break**: ``Row(..., wrap=True)``, so that nothing is cut off on a phone or at 400% zoom.
* **Colours of your own**: check them against 4.5:1. A state should not be told by its colour alone.
* ``Toasts`` **always on the page**, also when empty. A region that appears together with its first message is not read out. For
  the same reason, write a status of your own as ``Text("Saved" if self.saved else "", role="status")``.
* **An** ``aria_label`` **that starts with the visible text**, or none: people who speak to their computer say what they see.

To check your own pages, run `axe-core <https://github.com/dequelabs/axe-core>`_ in a browser test, for instance with
``axe-playwright-python``. It finds only a part of the problems. Trying the page with the keyboard and a screen reader finds the others.

What has been tested
--------------------

On every change, with Chromium, Firefox and WebKit:

* axe-core (WCAG 2.2 A and AA, and its best practices) over almost every component in every theme, light and dark,
  with a menu and a dialog open; the admin panel; signing up, signing in and settings in the ``user-platform``
  example; and the first page of the other examples except ``marketplace``.
* A page 320 pixels wide (400% zoom), reduced motion, forced colours (not in WebKit: Safari has none), and what
  the :kbd:`Tab` key reaches.
* Where the focus goes and what is announced after an error, a toast and a page change.

Before a release, with real screen readers: **NVDA** on Windows (Chromium and Firefox) and **VoiceOver** on macOS
(Chromium, WebKit and Safari). A program presses the keys and writes down every word that is said
(``tests/screenreader``). It goes through a refused form and a sent one, toasts, a page change, most kinds of field,
tabs, a menu, a dialog, a ``Disclosure``, a ``SortableList``, a ``DataGrid``, signing up in the ``user-platform``
example, and adding a row in the admin panel. In Safari itself it opens a page with a link and with a button, and uses a
menu. This is what they do not say:

* VoiceOver in Chromium says nothing when a Move button of a ``SortableList`` was pressed. The row did move, and its place is read
  at the next key. Moving with Space and the arrow keys is read at every step, and so are the buttons in Safari.
* NVDA uses Space and the arrow keys itself while it reads a page. There, the Move buttons are the way to sort.
* VoiceOver in WebKit reads a date field of ``DatePicker`` as "month" and a number, without its label.
* VoiceOver in WebKit says that a ``Disclosure`` was opened only when asked.
* VoiceOver in Safari often says nothing when a page has loaded. On a page with events, the browser runtime therefore
  gives the focus to the title, in an invisible line above the page: it was read 63 of 63 times. A page without events
  has no JavaScript and leaves it to VoiceOver.

What has not
------------

* **People who use a screen reader every day.** They notice what a program that listens does not. Nor has anybody tried
  JAWS, TalkBack, or VoiceOver on a phone. If you use one, reports are very welcome in
  `the issues <https://github.com/DutraIRS/Rational-Web/issues>`_.
* **The browser's own controls**, such as the calendar of a ``DatePicker``, are as accessible as the browser makes them.
