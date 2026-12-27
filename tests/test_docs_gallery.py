"""The component gallery of the docs is complete. That its examples run is checked when the docs are built."""

import re
from pathlib import Path

from rational import components
from rational.styling.theme import PRESETS

DOCS = Path(__file__).resolve().parent.parent / "docs"

# Nothing of their own to see: page regions, boxes without a look, wrappers, and what is no component.
NO_LOOK = {
    "Article", "Aside", "Container", "ErrorBoundary", "Footer", "GridView", "Header", "Main", "Nav", "Section",
    "Stack", "Suspense", "grid_view",
}  # fmt: skip


def test_every_component_with_a_look_is_in_the_gallery():
    shown = (DOCS / "gallery.rst").read_text("utf-8") + (DOCS / "previews" / "tasks.py").read_text("utf-8")
    missing = {name for name in components.__all__ if not re.search(rf"\b{name}\(", shown)}
    assert missing == NO_LOOK


def test_every_theme_is_in_the_theme_gallery_light_and_dark():
    page = (DOCS / "themes.rst").read_text("utf-8")
    shown = re.findall(r":theme: (\w+)\n +:mode: (\w+)", page)
    assert shown == [(theme, mode) for theme in PRESETS for mode in ("light", "dark")]
