"""Sphinx configuration for the Rational Web documentation.

Build locally:  python -m sphinx -W -b html docs docs/_build/html
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent / "_ext"))

import logging

import rational

# a11y_pygments, which the theme loads for its code colours, calls logging.basicConfig(level=INFO) when it is
# imported; Alembic then prints a line for each of its plugins while autodoc reads rational.backend.migrations.
# The previews (docs/_ext/live.py) would print two for each page they ask for.
for name in ("alembic", "httpx2", "rational"):
    logging.getLogger(name).setLevel(logging.WARNING)

project = "Rational Web"
author = "Iago Riveiro Santos Dutra"
copyright = "2026, Iago Riveiro Santos Dutra (public domain, Unlicense)"
release = rational.__version__.split("+")[0]  # the tag, or e.g. 0.2.0.dev3 between tags
version = ".".join(release.split(".")[:2])

extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.intersphinx",
    "sphinx.ext.viewcode",
    "live",  # docs/_ext/live.py: previews of the examples
]

autodoc_member_order = "bysource"
autodoc_typehints = "description"
# No "members" here: api.rst lists what is public, and Sphinx would add every other method to that.
autodoc_default_options = {"show-inheritance": True, "exclude-members": "model_config"}
intersphinx_mapping = {"python": ("https://docs.python.org/3", None)}

exclude_patterns = ["_build"]
html_theme = "furo"
html_title = "Rational Web" if ".dev" in release else f"Rational Web {release}"  # a .dev version is no release
html_static_path = ["_static"]
html_logo = "_static/logo.svg"  # the owl of Athena: wisdom and reason
html_favicon = "_static/logo.svg"
# Highlights in the logo's green: its emerald (#109868) darkened to keep links readable on white
# (5:1), its mint (#5ad991) on the dark theme.
html_theme_options = {
    "light_css_variables": {
        "color-brand-primary": "#0c7d56",
        "color-brand-content": "#0c7d56",
        "color-brand-visited": "#095e41",
        "color-highlighted-background": "#d6f5e4",
        "color-highlight-on-target": "#e8f9ef",
    },
    "dark_css_variables": {
        "color-brand-primary": "#5ad991",
        "color-brand-content": "#5ad991",
        "color-brand-visited": "#48b981",
        "color-highlighted-background": "#0f3d2e",
        "color-highlight-on-target": "#13372a",
    },
}
