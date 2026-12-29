4. Styling and responsive layout
================================

.. literalinclude:: steps/step4.py
   :caption: guestbook.py

Before, with no style of our own and the default theme:

.. live:: steps/step3.py

After, with the theme ``soft``, a few styles and a layout. The button *Dark mode* works here too:

.. live:: steps/step4.py

Themes
------

``App(theme="soft")`` picks a preset: ``modern``, ``minimal``, ``soft``, ``professional``,
``retro``, ``eink``, ``8bit`` or ``vaporwave``. Themes define colours, spacing, radius, fonts and shadows as CSS variables,
with light and dark variants. ``js.toggle_theme()`` switches between them **in the browser**,
with no server round trip, and remembers the choice in a cookie.

Here is the same guestbook with a menu to choose the theme. Only the name in ``App(theme=...)`` differs:

.. live:: steps/step4.py
   :theme: any

The :doc:`../themes` shows all eight side by side, and how to make your own.

Styles are values
-----------------

``Style(...)`` objects are immutable, so define them once and reuse them. ``a | b`` merges two
styles, with ``b`` winning. Values can be theme tokens (``"primary"``, ``"lg"``), numbers
(pixels) or any CSS value. Pseudo-states such as ``hover=Style(...)`` nest naturally.

These are the two styles of the guestbook, added one at a time. Point at the last card to see its shadow:

.. live::

   QUOTE = Style(font_size="lg", line_height=1.6)
   ACCENT = Style(border_left="4px solid var(--rw-color-primary)", hover=Style(shadow="md"), transition=True)

   Column(
       Card(Text("No style")),
       Card(Text("With QUOTE on the text", style=QUOTE)),
       Card(Text("With QUOTE on the text and ACCENT on the card", style=QUOTE), style=ACCENT),
   )

And this is a merge. The second card takes everything from ``ACCENT`` but the colour of its line:

.. live::

   ACCENT = Style(border_left="4px solid var(--rw-color-primary)", background="surface_alt")
   WARNING = ACCENT | Style(border_left="4px solid var(--rw-color-warning)")

   Row(Card("ACCENT", style=ACCENT), Card("WARNING", style=WARNING))

:doc:`../styling` has a picture of every colour, size, corner and shadow you can name.

You can also find a style by trying. With ``python guestbook.py --dev``, press **Rational** in the corner of the page, then
*Style*, and pick a card: the :ref:`style builder <style-builder>` changes it on the page and writes the ``Style(...)`` to
copy into your file.

Each styled element gets exactly one generated class, and identical styles share it. You never fight
CSS specificity.

Responsive without media queries…
----------------------------------

``Grid(min_column_width=240)`` places as many columns as fit, each at least 240px wide. It
adapts to any screen without a single breakpoint.

…and with them when you need them
---------------------------------

``Row(collapse="mobile")`` puts the form beside the messages on wider screens and stacks them
on phones. ``viewport={"mobile": Style(width="100%")}`` changes a style below 640px. The names
(``mobile``, ``tablet``, ``narrow``, ``desktop``, ``sm`` … ``xl``) are listed in :doc:`../styling`.

This is the guestbook on a phone, 360px wide. Compare it with the ones above:

.. live:: steps/step4.py
   :width: 360

Resize your browser window to watch the layout adapt.

Next: :doc:`05-data-and-api`.
