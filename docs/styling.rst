Styling and themes
==================

``Style``
---------

A :class:`~rational.Style` is an immutable, typed set of CSS declarations. ``None`` means
"unspecified" (never CSS ``none``). ``a | b`` merges right-biased; nested pseudo-state
and responsive styles merge recursively.

.. code-block:: python

   base = Style(color="on_primary", background="primary", padding=12, border_radius="md")
   button = base | Style(font_weight=600, hover=Style(background="primary_hover"))

Every element ends up with **one** generated class (``rw-<hash>``), so there are no
specificity battles; identical styles share a class across the page.

Values
------

* Numbers on length properties become pixels (``padding=12`` → ``12px``; ``0`` → ``0``).
* Scale tokens: spacing ``xs sm md lg xl 2xl 3xl``, radius ``none sm md lg xl full``,
  font sizes ``xs … 4xl``, shadows ``sm md lg``, fonts ``body heading mono``.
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

Values containing ``; { } < >`` or ``/*``, or a quote or bracket that is not closed, are rejected when
the ``Style`` or ``Theme`` is created, so the error points at your line and a value cannot reach past
its own declaration. A color that a visitor chose is still theirs: it may be unreadable, or a
``url(...)`` that loads an image from elsewhere. Check it with a pattern such as ``#[0-9a-f]{6}``.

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

``App(theme=...)`` takes a preset — ``modern``, ``minimal``, ``soft``,
``professional``, ``retro``, ``eink`` — or a :class:`~rational.Theme`. ``retro`` is the solid portal look of the
mid-2010s: a strong blue, white panels with 1px borders on light grey, Helvetica, square corners, flat
shadows and no animation, with a navy dark mode. ``eink`` is made for electronic paper, or to look like it: black, white
and nothing between, with lines instead of colours. What is chosen is inverted, popups have a heavy frame, what is
switched off is dashed, and nothing moves; its dark mode is the same in negative. ``theme_mode`` is ``"system"``
(follows the OS), ``"light"`` or ``"dark"``. Customize a preset::

   from rational.styling.theme import MODERN   # also MINIMAL, SOFT, PROFESSIONAL, RETRO, EINK

   brand = MODERN.with_colors(light={"primary": "#ff0066"}, dark={"primary": "#ff5c9a"})
   app = App(theme=brand)

For what a colour or a size cannot say, a theme takes CSS of its own. It comes after the base styles, and is written as
it is, so never put anything in it that a visitor typed::

   from dataclasses import replace

   dotted = replace(MODERN, name="dotted", rules="hr { border-style: dotted }")

A component's own classes come later still, so a rule about a component needs ``!important``. These attributes are
there for themes: ``data-rw-button`` and ``data-rw-badge`` (their value is the variant or the tone), ``data-rw-link``, and
``data-rw-selected`` on the selected rows of a ``DataGrid``.

Every theme includes a reset, a visible ``:focus-visible`` ring and
``prefers-reduced-motion`` support. ``App(theme=None)`` leaves the theme stylesheet out entirely,
for a site that brings its own (see :ref:`static-export`).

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
* Tailwind: point the CLI's content globs at your ``*.py`` files and serve its output. ``tailwind(play_cdn=True)``
  is for prototypes only: it is unpinned, compiles in the browser and needs inline styles, so it is rejected
  with ``csp=True``.
* The Rational theme and base CSS still load, so built-in components keep working next to framework classes.
  With ``bootstrap()``, Bootstrap's page colours (its ``--bs-body-bg``, ``--bs-body-color``, borders and
  muted text) follow the theme, in light, dark and system mode; its buttons, alerts and utility classes keep
  their own colours. The built-in components are checked with both adapters, under every theme in light and
  dark.

Layout primitives
-----------------

``Stack``, ``Row`` and ``Column`` wrap flexbox; ``Row(collapse="mobile")`` stacks
vertically below a breakpoint. ``Grid(min_column_width=240)`` fits as many columns as the
space allows without media queries; ``Grid(columns=3)`` collapses to one column on
mobile. ``Card``, ``Container``, ``Spacer``, ``Divider`` and the semantic ``Header``,
``Main``, ``Footer``, ``Nav``, ``Section``, ``Article``, ``Aside`` complete the set.

``Badge("new", tone="success")`` labels statuses, tags and counts (tones: ``neutral``,
``primary``, ``success``, ``warning``, ``danger``). ``Avatar("Ada Lovelace")`` shows a picture,
or the person's initials when there is no ``src``.

``Disclosure("Filters", *content)`` is a native ``<details>``: clicking the summary shows or hides
the content without JavaScript, and the theme styles the toggle and its marker (which turns when
it opens). ``open=True`` starts it open. ``open_from="lg"`` keeps it open, with no toggle, from
that breakpoint up — folded navigation or filters on phones, an open section on a desktop; the
widths come from the framework's own breakpoints, not copies. The WAI-ARIA pattern for site
navigation on small screens is a disclosure like this, not ``role="menu"``, and ``Menu`` needs the
runtime while ``Disclosure`` does not.
