Styling and themes
==================

``Style``
---------

A :class:`~rational.Style` is an immutable, typed set of CSS declarations. ``None`` means
"unspecified" (never CSS ``none``). ``a | b`` merges right-biased; nested pseudo-state
and responsive styles merge recursively. A shorthand in ``b`` replaces its parts in ``a``:
``Style(padding_x=18) | Style(padding=0)`` is ``Style(padding=0)``. Within one style the part wins:
``Style(margin=0, margin_left=40)``.

.. live::

   base = Style(color="on_primary", background="primary", padding=12, border_radius="md")
   button = base | Style(font_weight=600, hover=Style(background="primary_hover"))

   Row(h("div", "base", style=base), h("div", "button: point at it", style=button))

The menu *Theme* above a preview shows it, and every other preview that has this menu, in another theme.

Every styled element ends up with **one** generated class (``rw-<hash>``), so there are no
specificity battles; identical styles share a class across the page.

Values
------

* Numbers on length properties become pixels (``padding=12`` → ``12px``; ``0`` → ``0``).
* Scale tokens: spacing ``none xs sm md lg xl 2xl 3xl``, radius ``none sm md lg xl full``,
  font sizes ``xs … 4xl``, shadows ``none sm md lg``, fonts ``body heading mono``.
* Theme colour names (``primary``, ``on_surface``, ``muted`` …) become CSS variables, so
  light/dark switching needs no re-render.
* Shorthands: ``layout="vertical"|"horizontal"``, ``padding_x``/``padding_y``,
  ``margin_x``/``margin_y``, ``columns=3`` (equal grid tracks), ``border=True``,
  ``transition=True``, ``border_collapse=True`` (``False`` is ``separate``),
  ``line_clamp=2`` (two lines of text, then an ellipsis: it writes the ``-webkit-box`` set,
  and an explicit ``display``/``overflow`` on the same style wins).
* Table cells, long text and image filters: ``vertical_align``, ``overflow_wrap`` (``anywhere``),
  ``word_break``, ``filter`` (``drop-shadow(0 1px 2px black)``).
* Anything else: ``raw={"text-underline-offset": "3px"}``.

In ``--dev``, the :ref:`style builder <style-builder>` changes an element on the page and writes this code for you.

Values containing ``; { } < >`` or ``/*``, or a quote or bracket that is not closed, are rejected when
the ``Style`` or ``Theme`` is created, so the error points at your line and a value cannot reach past
its own declaration. A color that a visitor chose is still theirs: it may be unreadable, or a
``url(...)`` that loads an image from elsewhere. Check it with a pattern such as ``#[0-9a-f]{6}``.

The tokens in pictures
----------------------

A theme gives each name its value, so choose another one in the menu to see what changes.

Colours, for ``background``, ``color`` and ``border_color``:

.. live::

   from rational.styling.theme import COLOR_TOKENS

   Grid(
       *[
           Column(
               h("div", style=Style(background=name, height=44, border=True, border_radius="md")),
               Text(name, size="xs"),
               gap="xs",
           )
           for name in COLOR_TOKENS
       ],
       min_column_width=104,
   )

``on_primary`` is for text on ``primary``, and so on; the three ``..._text`` colours are darker (in the dark, lighter)
than their namesakes, to be read at small sizes (in ``eink`` they are the same).

Spacing, for ``padding``, ``margin`` and ``gap``:

.. live::

   def bar(name):
       return Style(background="primary", height=12, width=f"var(--rw-space-{name})")


   Column(
       *[
           Row(Text(name, size="sm", style=Style(width=40)), h("div", style=bar(name)))
           for name in ("xs", "sm", "md", "lg", "xl", "2xl", "3xl")
       ],
       gap="xs",
   )

Corners, for ``border_radius``:

.. live::

   box = Style(background="secondary", color="on_secondary", border=True, padding="md")

   Row(
       *[
           h("div", name, style=box | Style(border_radius=name))
           for name in ("none", "sm", "md", "lg", "xl", "full")
       ],
       wrap=True,
   )

Shadows, for ``shadow``:

.. live::

   box = Style(background="surface", border_radius="md", padding="lg")

   Row(
       *[h("div", name, style=box | Style(shadow=name)) for name in ("none", "sm", "md", "lg")],
       gap="lg",
       wrap=True,
   )

Font sizes, for ``font_size`` and ``Text(size=...)``:

.. live::

   Column(
       *[
           Text(f"{name}: the quick brown fox", size=name)
           for name in ("xs", "sm", "md", "lg", "xl", "2xl", "3xl", "4xl")
       ],
       gap="xs",
   )

Fonts, for ``font_family``:

.. live::

   Column(
       *[
           Text(f"{name}: the quick brown fox", style=Style(font_family=name))
           for name in ("body", "heading", "mono")
       ],
       gap="xs",
   )

States and responsiveness
-------------------------

.. code-block:: python

   Style(
       padding=24,
       hover=Style(background="surface_alt"),     # wrapped in @media (hover: hover)
       focus_visible=Style(outline="2px solid"),
       disabled=Style(opacity=0.5),               # :disabled and [aria-disabled=true]
       viewport={"mobile": Style(padding=12)},    # @media
       container={"compact": Style(layout="vertical")},  # @container
   )

Point at the first box, reach the second with the Tab key, and see how the third looks when it is off:

.. live::

   box = Style(
       padding="md",
       border=True,
       border_radius="md",
       background="surface",
       transition=True,
       hover=Style(background="primary", color="on_primary"),
       focus_visible=Style(outline="3px dashed var(--rw-color-primary)"),
       disabled=Style(opacity=0.4),
   )

   Row(
       h("button", "hover", style=box),
       h("button", "focus_visible", style=box),
       h("button", "disabled", style=box, disabled=True),
       wrap=True,
   )

One page on a wide screen and on a phone. ``collapse="mobile"`` puts the row's parts below each other, and
``viewport=`` changes the padding and the colour of the title:

.. literalinclude:: previews/responsive.py
   :start-at: TITLE

.. live:: previews/responsive.py
   :theme: any

.. live:: previews/responsive.py
   :theme: any
   :width: 360

Viewport breakpoints (overridable with ``App(breakpoints=...)``):

===========  =====================
``mobile``   below 640px
``tablet``   640px – 1023px
``narrow``   below 1024px
``desktop``  1024px and up
``sm``       640px and up
``md``       768px and up
``lg``       1024px and up
``xl``       1280px and up
===========  =====================

Container sizes: ``compact`` (below 480px), ``regular`` (480px and up), ``wide``
(900px and up). A container must establish itself with
``Style(container_type="inline-size")``.

Python never inspects the viewport: the browser evaluates the generated queries.

Themes
------

The :doc:`theme gallery <themes>` shows each of them, light and dark.

``App(theme=...)`` takes a preset — ``modern``, ``minimal``, ``soft``,
``professional``, ``retro``, ``eink``, ``8bit``, ``vaporwave`` — or a :class:`~rational.Theme`. ``retro`` is the solid portal look of the
mid-2010s: a strong blue, white panels with 1px borders on light grey, Helvetica, nearly square
corners, flat small shadows and no transitions, with a navy dark mode. ``eink`` is made for electronic paper, or to look
like it: black and white, with lines instead of colours. Most of what is chosen is inverted, popups have a heavy frame,
disabled buttons and fields are dashed, and only the loading bar moves; its dark mode is the same in negative.
``8bit`` is a home console of the eighties: hard pixel frames, blocks for buttons and a monospace font. ``vaporwave`` is
pink and cyan, pastel in light and neon in dark: a striped sun sets behind a grid, and titled cards and dialogs are
windows with a title bar. All presets use fonts that the visitor's system has.
``theme_mode`` is ``"system"`` (follows the OS), ``"light"`` or ``"dark"``. Customize a preset::

   from rational.styling.theme import MODERN   # also MINIMAL, SOFT, PROFESSIONAL, RETRO, EINK, EIGHT_BIT, VAPORWAVE

   brand = MODERN.with_colors(light={"primary": "#ff0066"}, dark={"primary": "#ff5c9a"})
   app = App(theme=brand)

For what a colour or a size cannot say, a theme takes CSS of its own. It comes after the base styles, and is written as
it is, so never put anything in it that a visitor typed::

   from dataclasses import replace

   dotted = replace(MODERN, name="dotted", rules="hr { border-style: dotted }")

A component's own classes come later still, so a rule about a component needs ``!important``. These attributes are
there for themes: ``data-rw-button`` and ``data-rw-badge`` (their value is the variant or the tone), ``data-rw-link``,
``data-rw-titled`` on a card or a dialog whose first child is its title, and ``data-rw-selected`` on the selected rows
of a ``DataGrid``.

Every theme includes a reset, a visible ``:focus-visible`` ring and
``prefers-reduced-motion`` support. ``App(theme=None)`` leaves the theme stylesheet out entirely,
for a site that brings its own (see :ref:`static-export`).

.. _own-fonts:

Fonts of your own
-----------------

``Theme(fonts=...)`` and ``Style(font_family=...)`` name a font. ``App(fonts=...)`` says where its files are, so that visitors
get it from your server::

   from dataclasses import replace

   from rational import App, FontFace
   from rational.styling.theme import MODERN

   app = App(
       theme=replace(MODERN, name="book", fonts={**MODERN.fonts, "body": "Vollkorn, serif"}),
       fonts=[
           FontFace("Vollkorn", "/static/fonts/vollkorn.woff2", weight="400 900", preload=True),
           FontFace("Vollkorn", "/static/fonts/vollkorn-italic.woff2", weight="400 900", style="italic"),
       ],
   )
   app.static("/static", "static")

``weight`` is one weight (``400`` unless you say so) or the range of a variable font. A browser loads a file when a page
uses it, and shows the next font of the list until then; ``display="optional"`` keeps that one if the file is late.
``preload=True`` loads the file at once, for a font at the top of every page. ``unicode_range="U+0000-00FF"`` tells
which characters a file has: a page without them does not load it.

The address is one of your app, right with ``--root-path`` and in a static export too, or an ``https://`` one, whose
server ``App(csp=True)`` then allows for fonts.

.. _root-style:

The page itself
---------------

``<html>`` and ``<body>`` belong to the document, so no component can carry their style. A few properties only
work there: ``overflow_y`` of the window, or the room that a sticky header needs above a ``#section`` link.
``App(root_style=...)`` is the ``Style`` of ``<html>``, on every page::

   app = App(root_style=Style(overflow_y="scroll", raw={"scroll-padding-top": "4rem"}))

``overflow_y="scroll"`` keeps the scrollbar on short pages too, so a centred column does not jump sideways between
a long page and a short one, or while a search box filters a list. ``raw={"scroll-behavior": "smooth"}`` and
``raw={"overscroll-behavior": "none"}`` belong here as well.

It takes everything a ``Style`` does (tokens, ``viewport=``), comes after the theme's own rules, and works with
``theme=None`` and in a static export. One page can differ: ``root_style`` on a ``Page`` is merged over the
app's, property by property. Set it on the class or in ``mount()``; it is read when the page is first drawn. ::

   class Board(Page):
       root_style = Style(overflow_y="hidden")

Bootstrap, Tailwind and other stylesheets
-----------------------------------------

Typed ``Style`` stays the default, but you can bring a CSS framework or your own files:

.. code-block:: python

    from rational import App, Asset, bootstrap, cx, h, tailwind

    App(adapter=bootstrap(js=True))                       # pinned jsDelivr build with integrity hashes
    App(adapter=tailwind(css="/static/tailwind.css"))     # CSS built by the Tailwind CLI
    App(stylesheets=["/static/site.css"], scripts=[Asset("https://cdn.example/x.js", integrity="sha384-...")])

    h("button", "Save", class_=cx("btn", {"btn-primary": primary}))   # class names on any element

* Assets go in every page's ``<head>``. Root-relative URLs are served by your app (mount a folder with
  ``app.static``) and honour ``--root-path``. Absolute URLs must be ``https://``.
* With ``App(csp=True)`` the origins of your external assets are added to ``script-src`` / ``style-src``
  and nothing else is loosened.
* ``bootstrap()`` knows the integrity hashes for 5.3.3; for another version pass
  ``integrity=(css_hash, js_hash)``.
* Tailwind: run its CLI in your project (version 4 finds the classes in ``*.py`` files by itself; in version 3, list the
  files in ``content``) and serve its output. ``tailwind(play_cdn=True)``
  is for prototypes only: it is unpinned, compiles in the browser and needs inline styles, so it is rejected
  with ``csp=True``.
* The Rational theme and base CSS still load, so built-in components keep working next to framework classes.
  With ``bootstrap()``, Bootstrap's page colours (its ``--bs-body-bg``, ``--bs-body-color``, borders and
  muted text) follow the theme, in light, dark and system mode; its buttons, alerts and utility classes keep
  their own colours. A test checks those page colours with the dark theme.

Layout primitives
-----------------

The :doc:`gallery` shows those that have a look, with their code.

``Stack``, ``Row`` and ``Column`` wrap flexbox; ``Row(collapse="mobile")`` stacks
vertically below a breakpoint. ``Grid(min_column_width=240)`` fits as many columns as the
space allows without media queries; ``Grid(columns=3)`` collapses to one column on
mobile. ``Card``, ``Container``, ``Spacer``, ``Divider`` and the semantic ``Header``,
``Main``, ``Footer``, ``Nav``, ``Section``, ``Article``, ``Aside`` complete the set.

``Badge("new", tone="success")`` labels statuses, tags and counts (tones: ``neutral``,
``primary``, ``success``, ``warning``, ``danger``). ``Avatar("Ada Lovelace")`` shows a picture,
or the person's initials when there is no ``src``.

``Disclosure("Filters", *content)`` is a native ``<details>``: clicking the summary shows or hides the content without
JavaScript, with the browser's own marker. ``open=True`` starts it open. The WAI-ARIA pattern for site navigation on
small screens is a disclosure like this, not ``role="menu"``, and ``Menu`` needs the runtime while ``Disclosure`` does
not.
