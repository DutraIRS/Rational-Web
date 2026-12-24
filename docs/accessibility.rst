Accessibility
=============

The built-in components aim at `WCAG 2.2 <https://www.w3.org/TR/WCAG22/>`_, level AA. This page says what they do for
you, what is left to you, and what has been tested.

What you get
------------

* **Names and descriptions.** Every control has a visible label, and its help and error text are tied to it. ``Image``
  needs an ``alt`` and ``DataGrid`` a ``caption``.
* **The keyboard.** Everything that can be clicked can be reached with :kbd:`Tab`, and shows that it has the focus.
  Tabs, menus and radio groups are one stop each; the arrow keys move inside them. ``Modal`` keeps the focus and
  gives it back when it closes, and a ``SortableList`` item can be picked up and moved with the keys.
* **What changed.** After a refused form, the focus goes to the first field with an error. ``Toasts``, the summary of a
  ``DataGrid`` and field errors are read out when they change. After client-side navigation, the focus goes to the new
  page's content.
* **Contrast.** Text in every theme, light and dark, is at least 4.5:1 against what it stands on.
* **The visitor's settings.** Themes follow the system's dark mode, stand still for *reduced motion*, and keep
  their states visible in *forced colors* (the contrast themes of Windows).

What is left to you
-------------------

* **Headings that skip no level**: one ``Heading(..., level=1)`` for the page, then 2, then 3. The title of a ``Card`` is
  level 3; right under the page's heading, write ``Card(title="Orders", title_level=2)``.
* **One** ``Main`` **per page**, and an ``aria_label`` on each ``Nav`` if there are several.
* **Rows that may break**: ``Row(..., wrap=True)``, so that nothing is cut off on a phone or at 400% zoom.
* **Colours of your own**: check them against 4.5:1. A state should not be told by its colour alone.
* ``Toasts`` **always on the page**, also when empty. A region that appears together with its first message is not read out.
* **An** ``aria_label`` **that starts with the visible text**, or none: people who speak to their computer say what they see.

To check your own pages, run `axe-core <https://github.com/dequelabs/axe-core>`_ in a browser test, for instance with
``axe-playwright-python``. It finds only a part of the problems. Trying the page with the keyboard and a screen reader finds the others.

What has been tested
--------------------

On every change, with Chromium, Firefox and WebKit:

* axe-core (WCAG 2.2 A and AA, and its best practices) over every component in every theme, light and dark, with a menu
  and a dialog open; the admin panel; signing up, signing in and settings in the ``user-platform`` example; and the first
  page of the other examples.
* A page 320 pixels wide (400% zoom), reduced motion, forced colours (not in WebKit: Safari has none), and what
  the :kbd:`Tab` key reaches.
* Where the focus goes and what is announced after an error, a toast and a page change.

What has not
------------

* **Screen readers.** Nobody has gone through the components with NVDA, JAWS or VoiceOver yet. What is written above
  about reading out follows the standards; it has not been heard. If you use one, reports are very welcome in
  `issue 46 <https://github.com/DutraIRS/Rational-Web/issues/46>`_.
* **The browser's own controls**, such as the calendar of a ``DatePicker``, are as accessible as the browser makes them.
