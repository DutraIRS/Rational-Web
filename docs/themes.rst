Theme gallery
=============

A theme decides the colours, spacing, corners, fonts and shadows of a whole app. Rational Web has eight. Pick one with
its name::

   app = App(theme="soft")

.. live-index::

Every preview in these docs is a page that Rational drew when the docs were built, not a drawing. Below, each theme
shows the same page, first light, then dark; the page's code is at the end. Many of the other examples in the docs
have a menu *Theme* above them: it changes all of those at once.

Modern
------

The default. Indigo on cool greys, with rounded corners and soft shadows. ::

   app = App(theme="modern")

.. container:: live-pair

   .. live:: previews/bakery.py
      :theme: modern
      :mode: light

   .. live:: previews/bakery.py
      :theme: modern
      :mode: dark

Minimal
-------

Black on white, thin lines, small corners, and no shadows on cards. ::

   app = App(theme="minimal")

.. container:: live-pair

   .. live:: previews/bakery.py
      :theme: minimal
      :mode: light

   .. live:: previews/bakery.py
      :theme: minimal
      :mode: dark

Soft
----

Teal on warm paper, with very round corners. ::

   app = App(theme="soft")

.. container:: live-pair

   .. live:: previews/bakery.py
      :theme: soft
      :mode: light

   .. live:: previews/bakery.py
      :theme: soft
      :mode: dark

Professional
------------

Deep blue on cool greys. Its spacing is a tenth tighter, for pages that hold a lot. ::

   app = App(theme="professional")

.. container:: live-pair

   .. live:: previews/bakery.py
      :theme: professional
      :mode: light

   .. live:: previews/bakery.py
      :theme: professional
      :mode: dark

Retro
-----

The solid portal look of the mid-2010s: a strong blue, white panels with 1px borders on light grey, Helvetica, nearly
square corners and no transitions. Dark is navy. ::

   app = App(theme="retro")

.. container:: live-pair

   .. live:: previews/bakery.py
      :theme: retro
      :mode: light

   .. live:: previews/bakery.py
      :theme: retro
      :mode: dark

E-ink
-----

Made for electronic paper, or to look like it: black and white, with lines instead of colours. Most of what
is chosen is inverted, popups have a heavy frame, disabled buttons and fields are dashed, and only the loading bar moves.
Dark is the same in negative. ::

   app = App(theme="eink")

.. container:: live-pair

   .. live:: previews/bakery.py
      :theme: eink
      :mode: light

   .. live:: previews/bakery.py
      :theme: eink
      :mode: dark

8-bit
-----

A home console of the eighties. Every frame is made of hard pixels with the corners left out, buttons are blocks that are
pressed in, a progress bar is an energy bar, and nothing is round, blurred or animated smoothly. Light is a level under a
blue sky; dark is the blue menu of a role-playing game. ::

   app = App(theme="8bit")

.. container:: live-pair

   .. live:: previews/bakery.py
      :theme: 8bit
      :mode: light

   .. live:: previews/bakery.py
      :theme: 8bit
      :mode: dark

Vaporwave
---------

Pink and cyan: pastel in light, neon in dark. A striped sun sets behind a grid that runs to the horizon, the title of the
page is chrome, and cards and dialogs with a title are windows with a title bar. The scene stands still, and text is
readable on every part of it. ::

   app = App(theme="vaporwave")

.. container:: live-pair

   .. live:: previews/bakery.py
      :theme: vaporwave
      :mode: light

   .. live:: previews/bakery.py
      :theme: vaporwave
      :mode: dark

Your own
--------

Start from the preset that is nearest and change what you need. ``with_colors`` changes colours; ``replace``, from
Python's ``dataclasses``, changes the other scales:

.. live::

   from dataclasses import replace

   from rational.styling.theme import MODERN, RADIUS

   brand = replace(
       MODERN.with_colors(
           light={"primary": "#be185d", "primary_hover": "#9d174d", "secondary": "#fce7f3", "on_secondary": "#9d174d"},
           dark={"primary": "#f472b6", "primary_hover": "#f9a8d4", "secondary": "#500724", "on_secondary": "#fbcfe8"},
       ),
       name="brand",
       radius={**RADIUS, "sm": "0", "md": "0", "lg": "0"},
   )
   app = App(theme=brand)


   @app.page("/")
   class Home(Page):
       def render(self):
           return Main(
               Card(
                   Row(Heading("Your brand"), Badge("New", tone="primary")),
                   Input("Email", type="email", placeholder="you@example.com"),
                   Row(Button("Sign up"), Button("Later", variant="secondary")),
               ),
               style=Style(padding="lg"),
           )

:doc:`styling` lists the names of all colours and sizes, and says how a theme adds CSS of its own.

The page of the previews
------------------------

.. literalinclude:: previews/bakery.py
