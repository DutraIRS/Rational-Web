"""Themes: semantic design tokens compiled to CSS custom properties."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Literal

from .responsive import DEFAULT_BREAKPOINTS
from .style import check_value

ThemeMode = Literal["light", "dark", "system"]

COLOR_TOKENS = (
    "primary",
    "primary_hover",
    "on_primary",
    "secondary",
    "secondary_hover",
    "on_secondary",
    "background",
    "on_background",
    "surface",
    "surface_alt",
    "on_surface",
    "border",
    "muted",
    "danger",
    "danger_hover",
    "on_danger",
    "success",
    "success_text",
    "warning",
    "warning_text",
    "danger_text",
    "focus",
)

SPACE = {"none": "0", "xs": "4px", "sm": "8px", "md": "16px", "lg": "24px", "xl": "32px", "2xl": "48px", "3xl": "64px"}
RADIUS = {"none": "0", "sm": "4px", "md": "8px", "lg": "12px", "xl": "20px", "full": "9999px"}
FONT_SIZE = {
    "xs": "0.75rem",
    "sm": "0.875rem",
    "md": "1rem",
    "lg": "1.125rem",
    "xl": "1.375rem",
    "2xl": "1.75rem",
    "3xl": "2.25rem",
    "4xl": "3rem",
}
FONTS = {
    "body": 'system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif',
    "heading": "inherit",
    "mono": 'ui-monospace, "SF Mono", "Cascadia Code", Menlo, Consolas, monospace',
}
SHADOWS = {
    "none": "none",
    "sm": "0 1px 2px rgb(0 0 0 / 0.06)",
    "md": "0 2px 8px rgb(0 0 0 / 0.08), 0 1px 2px rgb(0 0 0 / 0.04)",
    "lg": "0 12px 32px rgb(0 0 0 / 0.12), 0 2px 6px rgb(0 0 0 / 0.06)",
}

_TOKEN = re.compile(r"[\w-]+", re.ASCII)


@dataclass(frozen=True)
class Theme:
    """A named set of colors (``light`` and ``dark``) and scales for space, radius, font size, fonts and shadows.

    ``rules`` is CSS of your own that comes after the base styles, for what a color or a size cannot say. It is written
    as it is, so never put anything in it that a visitor typed.

    Raises:
        ValueError: a color is missing, or a token's name or value could not be written into the style sheet
            safely (a tenant's own colors may come from a form).
    """

    name: str
    light: Mapping[str, str]
    dark: Mapping[str, str]
    space: Mapping[str, str] = field(default_factory=lambda: dict(SPACE))
    radius: Mapping[str, str] = field(default_factory=lambda: dict(RADIUS))
    font_size: Mapping[str, str] = field(default_factory=lambda: dict(FONT_SIZE))
    fonts: Mapping[str, str] = field(default_factory=lambda: dict(FONTS))
    shadows: Mapping[str, str] = field(default_factory=lambda: dict(SHADOWS))
    motion: str = "160ms"
    density: float = 1.0
    rules: str = ""

    def __post_init__(self) -> None:
        if "</" in self.rules:
            raise ValueError(f"theme {self.name!r}: rules is CSS, so it cannot hold '</'")
        for mode in ("light", "dark"):
            missing = set(COLOR_TOKENS) - set(getattr(self, mode))
            if missing:
                raise ValueError(f"theme {self.name!r} ({mode}) is missing colors: {sorted(missing)}")
        for scale in ("light", "dark", "space", "radius", "font_size", "fonts", "shadows"):
            for token, value in getattr(self, scale).items():
                if not _TOKEN.fullmatch(token):
                    raise ValueError(f"theme {self.name!r}: {token!r} cannot be the name of a {scale} token")
                check_value(f"{scale}[{token!r}]", str(value))
        check_value("motion", self.motion)

    def with_colors(self, *, light: Mapping[str, str] | None = None, dark: Mapping[str, str] | None = None) -> Theme:
        """Return a copy with some color tokens overridden (or new ones added)."""
        return replace(self, light={**self.light, **(light or {})}, dark={**self.dark, **(dark or {})})

    @property
    def color_names(self) -> frozenset[str]:
        """The names of the theme's color tokens."""
        return frozenset(self.light) | frozenset(self.dark)

    def css(self, mode: ThemeMode = "system") -> str:
        """The theme as CSS custom properties, followed by the base styles.

        With ``mode="system"`` the dark colors also apply when the visitor's system prefers them.
        """

        def colors(values: Mapping[str, str]) -> str:
            return "".join(f"--rw-color-{_dash(k)}:{v};" for k, v in values.items())

        scales = "".join(
            [f"--rw-space-{k}:{_scale(v, self.density)};" for k, v in self.space.items()]
            + [f"--rw-radius-{k}:{v};" for k, v in self.radius.items()]
            + [f"--rw-font-size-{k}:{v};" for k, v in self.font_size.items()]
            + [f"--rw-font-{k}:{v};" for k, v in self.fonts.items()]
            + [f"--rw-shadow-{k}:{v};" for k, v in self.shadows.items()]
            + [f"--rw-motion:{self.motion};"]
        )
        light, dark = colors(self.light), colors(self.dark)
        parts = [f":root{{{scales}{light}color-scheme:light;}}"]
        if mode == "system":
            parts.append(
                f"@media (prefers-color-scheme: dark){{:root:not([data-theme=light]){{{dark}color-scheme:dark;}}}}"
            )
        parts.append(f":root[data-theme=dark]{{{dark}color-scheme:dark;}}")
        parts.append(f":root[data-theme=light]{{{light}color-scheme:light;}}")
        return "".join(parts) + BASE_CSS + _OPEN_FROM_CSS + self.rules


def _dash(name: str) -> str:
    return name.replace("_", "-")


def _scale(value: str, density: float) -> str:
    if density == 1.0 or not value.endswith("px"):
        return value
    return f"{round(float(value[:-2]) * density, 2):g}px"


BASE_CSS = (
    "*,*::before,*::after{box-sizing:border-box}"
    "html{-webkit-text-size-adjust:100%;text-size-adjust:100%}"
    "body{margin:0;min-height:100vh;font-family:var(--rw-font-body);font-size:var(--rw-font-size-md);"
    "line-height:1.55;background:var(--rw-color-background);color:var(--rw-color-on-background);"
    "-webkit-font-smoothing:antialiased}"
    "h1,h2,h3,h4,h5,h6{font-family:var(--rw-font-heading);line-height:1.2;margin:0}"
    "p{margin:0}"
    "img,svg,video{display:block;max-width:100%;height:auto}"
    "button,input,select,textarea{font:inherit;color:inherit}"
    "a{color:var(--rw-color-primary)}"
    # A link in a sentence needs more than its color (WCAG 1.4.1). A Style on the link still decides: :where() has no
    # weight of its own.
    ":where([data-rw-link]){text-decoration:none}:where(p [data-rw-link]){text-decoration:underline}"
    ":focus-visible{outline:2px solid var(--rw-color-focus);outline-offset:2px}"
    # WebKit does not count date and time fields as text fields, so their keyboard focus is not :focus-visible
    "input:is([type=date],[type=time],[type=datetime-local],[type=month],[type=week]):focus"
    "{outline:2px solid var(--rw-color-focus);outline-offset:2px}"
    "[hidden]{display:none!important}"
    "rw-island,rw-slot{display:contents}"
    "[aria-invalid=true]{border-color:var(--rw-color-danger)!important}"
    ".rw-sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;"
    "clip:rect(0,0,0,0);white-space:nowrap;border:0}"
    "[aria-busy=true]{cursor:progress}"
    "[data-rw-drag]{cursor:grab}"
    "[data-rw-dragging]{opacity:.6}"
    "[data-rw-drop-over]{outline:2px dashed var(--rw-color-primary);outline-offset:2px}"
    "[data-rw-upload-list] progress{width:8em;vertical-align:middle}"
    "[data-rw-upload-list] [data-rw-status=error]{color:var(--rw-color-danger-text)}"
    "[data-rw-upload-list] [data-rw-status=done]::after{content:'\\2713';color:var(--rw-color-primary)}"
    "html[data-rw-busy]::before{content:'';position:fixed;top:0;left:0;right:0;height:3px;z-index:2147483647;"
    "background:var(--rw-color-primary);transform-origin:left;opacity:0;"
    "animation:rw-progress 1.2s ease-in-out .15s infinite}"
    "@keyframes rw-progress{from{transform:scaleX(0);opacity:1}to{transform:scaleX(1);opacity:1}}"
    ".rw-skeleton{background:linear-gradient(90deg,var(--rw-color-surface-alt) 25%,var(--rw-color-border) 50%,"
    "var(--rw-color-surface-alt) 75%);background-size:200% 100%;border-radius:6px;"
    "animation:rw-shimmer 1.4s linear infinite}"
    "@keyframes rw-shimmer{from{background-position:200% 0}to{background-position:-200% 0}}"
    "[role=tab][aria-selected=true]{border-bottom-color:var(--rw-color-primary)!important;"
    "color:var(--rw-color-primary)!important}"
    "[role=listbox] [role=option][aria-selected=true]{background:var(--rw-color-primary);"
    "color:var(--rw-color-on-primary)}"
    "[role=option][data-current]{font-weight:650}"
    "dialog::backdrop{background:rgba(0,0,0,.5)}"
    # The Disclosure component (<details>): a themed toggle with a marker that turns when it opens.
    ".rw-disclosure>summary{display:flex;align-items:center;gap:var(--rw-space-sm);cursor:pointer;"
    "list-style:none;padding:var(--rw-space-xs) 0;font-weight:600}"
    ".rw-disclosure>summary::-webkit-details-marker{display:none}"
    '.rw-disclosure>summary::after{content:"\\25BE";margin-left:auto;color:var(--rw-color-muted);'
    "transition:transform var(--rw-motion) ease}"
    ".rw-disclosure[open]>summary::after{transform:rotate(180deg)}"
    ".rw-disclosure-content{display:flex;flex-direction:column;gap:var(--rw-space-md);"
    "padding-top:var(--rw-space-xs)}"
    # Windows high contrast replaces every color and shows transparent borders: say again what is selected.
    "@media (forced-colors: active){"
    "[role=tab]:not([aria-selected=true]){border-bottom-color:Canvas!important}"
    "[role=tab][aria-selected=true]{border-bottom-color:Highlight!important}"
    "[role=listbox] [role=option][aria-selected=true]{forced-color-adjust:none;background:Highlight;"
    "color:HighlightText}"
    "html[data-rw-busy]::before{forced-color-adjust:none;background:Highlight}}"
    "@media (prefers-reduced-motion: reduce){*,*::before,*::after{animation-duration:0.01ms!important;"
    "animation-iteration-count:1!important;transition-duration:0.01ms!important;scroll-behavior:auto!important}}"
)

# Disclosure(open_from=...): from the named breakpoint up, the content is always shown (the browser
# hides what a closed <details> holds in ::details-content; this makes it visible) and the toggle is
# plain text. The conditions come from the framework's default breakpoints, the one place the widths
# live, so nothing copies them by hand to drift.
_OPEN_FROM_CSS = "".join(
    f"@media {bp.condition()}{{.rw-disclosure[data-open-from={name}]>summary{{display:none}}"
    f".rw-disclosure[data-open-from={name}]::details-content{{content-visibility:visible;display:contents}}}}"
    for name, bp in sorted(DEFAULT_BREAKPOINTS.items(), key=lambda item: item[1].sort_key())
)


MODERN = Theme(
    name="modern",
    light={
        "success_text": "#166534",
        "warning_text": "#92400e",
        "danger_text": "#991b1b",
        "primary": "#4f46e5",
        "primary_hover": "#4338ca",
        "on_primary": "#ffffff",
        "secondary": "#eef2ff",
        "secondary_hover": "#e0e7ff",
        "on_secondary": "#3730a3",
        "background": "#f8fafc",
        "on_background": "#0f172a",
        "surface": "#ffffff",
        "surface_alt": "#f1f5f9",
        "on_surface": "#0f172a",
        "border": "#e2e8f0",
        "muted": "#617187",
        "danger": "#d82525",
        "danger_hover": "#b91c1c",
        "on_danger": "#ffffff",
        "success": "#16a34a",
        "warning": "#d97706",
        "focus": "#6366f1",
    },
    dark={
        "success_text": "#86efac",
        "warning_text": "#fde68a",
        "danger_text": "#fecaca",
        "primary": "#818cf8",
        "primary_hover": "#a5b4fc",
        "on_primary": "#0b1020",
        "secondary": "#1e1b4b",
        "secondary_hover": "#312e81",
        "on_secondary": "#c7d2fe",
        "background": "#0b1020",
        "on_background": "#e2e8f0",
        "surface": "#131a2e",
        "surface_alt": "#1a2238",
        "on_surface": "#e2e8f0",
        "border": "#26304a",
        "muted": "#94a3b8",
        "danger": "#f87171",
        "danger_hover": "#fca5a5",
        "on_danger": "#1a0505",
        "success": "#4ade80",
        "warning": "#fbbf24",
        "focus": "#a5b4fc",
    },
)

MINIMAL = Theme(
    name="minimal",
    light={
        "success_text": "#1b5e20",
        "warning_text": "#8f5300",
        "danger_text": "#a31f1f",
        "primary": "#111111",
        "primary_hover": "#333333",
        "on_primary": "#ffffff",
        "secondary": "#f2f2f2",
        "secondary_hover": "#e6e6e6",
        "on_secondary": "#111111",
        "background": "#ffffff",
        "on_background": "#111111",
        "surface": "#ffffff",
        "surface_alt": "#f7f7f7",
        "on_surface": "#111111",
        "border": "#e5e5e5",
        "muted": "#6b6b6b",
        "danger": "#c62828",
        "danger_hover": "#a31f1f",
        "on_danger": "#ffffff",
        "success": "#2e7d32",
        "warning": "#b26a00",
        "focus": "#111111",
    },
    dark={
        "success_text": "#a5d6a7",
        "warning_text": "#ffe0b2",
        "danger_text": "#ffcdd2",
        "primary": "#f5f5f5",
        "primary_hover": "#d4d4d4",
        "on_primary": "#111111",
        "secondary": "#1f1f1f",
        "secondary_hover": "#2a2a2a",
        "on_secondary": "#f5f5f5",
        "background": "#0d0d0d",
        "on_background": "#ededed",
        "surface": "#141414",
        "surface_alt": "#1b1b1b",
        "on_surface": "#ededed",
        "border": "#2a2a2a",
        "muted": "#9a9a9a",
        "danger": "#ef5350",
        "danger_hover": "#e57373",
        "on_danger": "#111111",
        "success": "#66bb6a",
        "warning": "#ffb74d",
        "focus": "#f5f5f5",
    },
    radius={**RADIUS, "sm": "2px", "md": "4px", "lg": "6px", "xl": "10px"},
    shadows={**SHADOWS, "sm": "none", "md": "none", "lg": "0 8px 24px rgb(0 0 0 / 0.08)"},
)

SOFT = Theme(
    name="soft",
    light={
        "success_text": "#065f46",
        "warning_text": "#92400e",
        "danger_text": "#9f1239",
        "primary": "#0f766e",  # dark enough for white text at 5.47:1 (WCAG AA); #0d9488 was 3.74:1
        "primary_hover": "#115e59",
        "on_primary": "#ffffff",
        "secondary": "#e6f4f1",
        "secondary_hover": "#d3ece7",
        "on_secondary": "#115e59",
        "background": "#fbf8f4",
        "on_background": "#292524",
        "surface": "#ffffff",
        "surface_alt": "#f5f0ea",
        "on_surface": "#292524",
        "border": "#ebe3d9",
        "muted": "#736c68",
        "danger": "#d61c44",
        "danger_hover": "#be123c",
        "on_danger": "#ffffff",
        "success": "#059669",
        "warning": "#d97706",
        "focus": "#14b8a6",
    },
    dark={
        "success_text": "#6ee7b7",
        "warning_text": "#fde68a",
        "danger_text": "#fecdd3",
        "primary": "#2dd4bf",
        "primary_hover": "#5eead4",
        "on_primary": "#042f2e",
        "secondary": "#123a37",
        "secondary_hover": "#17504b",
        "on_secondary": "#99f6e4",
        "background": "#1c1917",
        "on_background": "#e7e5e4",
        "surface": "#262220",
        "surface_alt": "#2e2926",
        "on_surface": "#e7e5e4",
        "border": "#3a3431",
        "muted": "#a8a29e",
        "danger": "#fb7185",
        "danger_hover": "#fda4af",
        "on_danger": "#1c0a10",
        "success": "#34d399",
        "warning": "#fbbf24",
        "focus": "#5eead4",
    },
    radius={**RADIUS, "sm": "8px", "md": "14px", "lg": "20px", "xl": "28px"},
)

PROFESSIONAL = Theme(
    name="professional",
    light={
        "success_text": "#14532d",
        "warning_text": "#78350f",
        "danger_text": "#7f1d1d",
        "primary": "#1d4ed8",
        "primary_hover": "#1e40af",
        "on_primary": "#ffffff",
        "secondary": "#e8eef8",
        "secondary_hover": "#d7e1f2",
        "on_secondary": "#1e3a8a",
        "background": "#f4f6f9",
        "on_background": "#111827",
        "surface": "#ffffff",
        "surface_alt": "#f0f2f5",
        "on_surface": "#111827",
        "border": "#d8dde5",
        "muted": "#5b6474",
        "danger": "#b91c1c",
        "danger_hover": "#991b1b",
        "on_danger": "#ffffff",
        "success": "#15803d",
        "warning": "#b45309",
        "focus": "#2563eb",
    },
    dark={
        "success_text": "#bbf7d0",
        "warning_text": "#fde68a",
        "danger_text": "#fecaca",
        "primary": "#60a5fa",
        "primary_hover": "#93c5fd",
        "on_primary": "#081225",
        "secondary": "#16243d",
        "secondary_hover": "#1e3254",
        "on_secondary": "#bfdbfe",
        "background": "#0d131c",
        "on_background": "#e5e7eb",
        "surface": "#141b26",
        "surface_alt": "#1a2330",
        "on_surface": "#e5e7eb",
        "border": "#273244",
        "muted": "#9ca3af",
        "danger": "#f87171",
        "danger_hover": "#fca5a5",
        "on_danger": "#1f0707",
        "success": "#4ade80",
        "warning": "#fbbf24",
        "focus": "#93c5fd",
    },
    radius={**RADIUS, "sm": "3px", "md": "6px", "lg": "8px", "xl": "12px"},
    density=0.9,
)

# The solid job-board and portal look of the mid-2010s: a strong blue, white panels with 1px borders on light
# grey, Helvetica, square-ish corners, flat shadows and no animation. Dark mode keeps it, in navy.
_HELVETICA = '"Helvetica Neue", Helvetica, Arial, sans-serif'

RETRO = Theme(
    name="retro",
    light={
        "success_text": "#386e39",
        "warning_text": "#7b6135",
        "danger_text": "#9f403e",
        "primary": "#1f6fb2",
        "primary_hover": "#185a91",
        "on_primary": "#ffffff",
        "secondary": "#f1f3f5",
        "secondary_hover": "#e3e7eb",
        "on_secondary": "#2b3540",
        "background": "#eef0f2",
        "on_background": "#2b3540",
        "surface": "#ffffff",
        "surface_alt": "#f7f8f9",
        "on_surface": "#2b3540",
        "border": "#d5dae0",
        "muted": "#5f6a76",
        "danger": "#c9302c",
        "danger_hover": "#ac2925",
        "on_danger": "#ffffff",
        "success": "#3a8a3f",
        "warning": "#d9822b",
        "focus": "#1f6fb2",
    },
    dark={
        "success_text": "#a3d9a3",
        "warning_text": "#f5d29b",
        "danger_text": "#f2b8b6",
        "primary": "#5aa7e6",
        "primary_hover": "#7dbbec",
        "on_primary": "#0b1620",
        "secondary": "#1f2d3c",
        "secondary_hover": "#283a4d",
        "on_secondary": "#d3dde7",
        "background": "#111a24",
        "on_background": "#e3e8ed",
        "surface": "#17222e",
        "surface_alt": "#1d2a38",
        "on_surface": "#e3e8ed",
        "border": "#2c3b4b",
        "muted": "#9aa7b4",
        "danger": "#e66864",
        "danger_hover": "#ec817e",
        "on_danger": "#1a0606",
        "success": "#5cb85c",
        "warning": "#f0ad4e",
        "focus": "#7dbbec",
    },
    radius={**RADIUS, "sm": "2px", "md": "3px", "lg": "4px", "xl": "4px"},
    font_size={
        **FONT_SIZE,
        "md": "0.9375rem",
        "lg": "1.0625rem",
        "xl": "1.25rem",
        "2xl": "1.5rem",
        "3xl": "1.875rem",
        "4xl": "2.25rem",
    },
    fonts={**FONTS, "body": _HELVETICA, "heading": _HELVETICA},
    shadows={**SHADOWS, "sm": "0 1px 1px rgb(0 0 0 / 0.04)", "md": "0 1px 2px rgb(0 0 0 / 0.08)"},
    motion="0ms",
    density=0.9,
)

# Black, white and nothing between: no gray, no shadow and no fade, which an electronic paper screen shows badly. What a
# color says elsewhere, a line says here: chosen things are inverted, popups have a heavy frame, what is off is dashed.
# Inverting swaps the tokens themselves, so whatever is inside (a link, a button, a badge) is still readable.
_PAPER_TOKENS = frozenset(
    ("on_primary", "on_danger", "background", "surface", "surface_alt", "secondary", "secondary_hover")
)
_INK, _PAPER = "var(--rw-color-on-surface)", "var(--rw-color-surface)"
_INVERT = f"background:{_INK}!important;color:{_PAPER}!important"
_SWAP = "".join(
    f"--rw-color-{name.replace('_', '-')}:var(--rw-color-{'ink' if name in _PAPER_TOKENS else 'paper'});"
    for name in COLOR_TOKENS
)
_EINK_RULES = (
    # What is chosen is inverted, what is under the pointer has a line around it.
    f"::selection,mark{{background:{_INK};color:{_PAPER}}}mark{{padding:0 .15em}}"
    f"[role=menuitem]:hover,[role=option]:hover{{background:none!important;box-shadow:inset 0 0 0 1px {_INK}}}"
    "[data-rw-badge]{background:none!important;color:inherit!important;box-shadow:inset 0 0 0 1.5px currentColor}"
    "[data-rw-badge=warning]{box-shadow:none;outline:1.5px dashed currentColor;outline-offset:-1.5px}"
    "[data-rw-selected],[role=menuitem]:focus,[role=listbox] [aria-selected=true],[data-toast][role=alert],"
    f"[data-rw-badge=danger]{{{_SWAP}background:{_PAPER}!important;color:{_INK}!important}}"
    # Buttons: solid, thin line, heavy line (danger), and dashed when off.
    f"[data-rw-button=secondary]{{border-color:{_INK}!important}}"
    f"[data-rw-button=danger]{{background:{_PAPER}!important;color:{_INK}!important;border-color:{_INK}!important;"
    f"box-shadow:inset 0 0 0 1.5px {_INK}}}"
    f"@media (hover:hover){{[data-rw-button]:hover{{{_INVERT}}}"
    f"[data-rw-button=primary]:hover{{background:{_PAPER}!important;color:{_INK}!important;border-color:{_INK}!important}}}}"
    f"[data-rw-button]:is(:disabled,[aria-disabled=true]){{background:{_PAPER}!important;color:{_INK}!important;"
    f"border:1px dashed {_INK}!important;box-shadow:none;opacity:1!important}}"
    ":is(input,select,textarea):disabled{opacity:1!important;border-style:dashed!important}"
    "::placeholder{font-style:italic}"
    # The browser draws an empty box in gray.
    "input[type=checkbox]:not(:checked,:indeterminate),input[type=radio]:not(:checked){appearance:none;"
    "border:1.5px solid currentColor;border-radius:3px}input[type=radio]:not(:checked){border-radius:50%}"
    f"[aria-invalid=true]{{box-shadow:inset 0 0 0 1px {_INK}}}[data-rw-error-for]{{font-weight:700}}"
    # Tabs are folder tabs: the chosen one is open to what is under it.
    f"[role=tablist]{{gap:0!important;border-bottom:0!important;box-shadow:inset 0 -1px {_INK}}}"
    "[role=tab]{border:1px solid transparent!important;border-radius:var(--rw-radius-md) var(--rw-radius-md) 0 0;"
    "font-weight:450!important}"
    f"[role=tab][aria-selected=true]{{border-color:{_INK} {_INK} {_PAPER}!important;font-weight:650!important}}"
    # Popups lie on the page: a heavy frame, and behind a dialog every other dot of the page is left out.
    "dialog,[role=menu],[role=listbox],[data-toast],[data-rw-notice]"
    f"{{border:3px solid {_INK}!important;box-shadow:none!important}}"
    "[data-toast][role=alert]{border-color:var(--rw-color-ink)!important}"
    f"dialog::backdrop{{background:repeating-conic-gradient({_PAPER} 0 25%,transparent 0 50%) 0 0/2px 2px}}"
    # Tables have every line.
    f"table :is(th,td):not(:last-child){{border-right:1px solid {_INK}}}"
    "table tbody:last-child tr:last-child>td{border-bottom:0!important}"
    # Links outside of menus are always underlined; one that leaves the site is dashed.
    ":where([data-rw-link]:not(nav *)){text-decoration:underline}"
    "[data-rw-link][target=_blank]{text-decoration-style:dashed}code,kbd{font-weight:700}"
    f"progress{{appearance:none;height:8px;border:1px solid {_INK};border-radius:99px;overflow:hidden}}"
    f"progress::-webkit-progress-bar{{background:{_PAPER}}}progress::-webkit-progress-value{{background:{_INK}}}"
    f"progress::-moz-progress-bar{{background:{_INK}}}"
    f".rw-skeleton{{background:none;border:1px dashed {_INK};animation:none}}"
    "html[data-rw-busy]::before{animation-timing-function:steps(4)}"
)


def _two_colors(ink: str, paper: str) -> dict[str, str]:
    return {name: paper if name in _PAPER_TOKENS else ink for name in COLOR_TOKENS} | {"ink": ink, "paper": paper}


EINK = Theme(
    name="eink",
    light=_two_colors("#000000", "#ffffff"),
    dark=_two_colors("#ffffff", "#000000"),
    radius={**RADIUS, "sm": "4px", "md": "8px", "lg": "10px"},
    shadows=dict.fromkeys(SHADOWS, "none"),
    motion="0ms",
    rules=_EINK_RULES,
)

# A home console of the eighties: by day a level under a blue sky, by night the blue windows of a role-playing game.
# Nothing is round and nothing is blurred: a frame is four hard shadows, which leave a pixel out at each corner.
_EDGE = "var(--rw-color-border)"
_WINDOW = f"0 -3px {_EDGE}, 0 3px {_EDGE}, -3px 0 {_EDGE}, 3px 0 {_EDGE}"
_THIN_WINDOW = _WINDOW.replace("3px", "2px")
_CHECK_MARK = (  # in pixels of 2px
    "polygon(0 4px,2px 4px,2px 6px,4px 6px,4px 8px,6px 8px,6px 6px,8px 6px,8px 4px,10px 4px,10px 2px,12px 2px,12px 0,"
    "14px 0,14px 4px,12px 4px,12px 6px,10px 6px,10px 8px,8px 8px,8px 10px,6px 10px,6px 12px,4px 12px,4px 10px,2px 10px,"
    "2px 8px,0 8px)"
)
_EIGHT_BIT_RULES = (
    ":where(h1,h2,h3,[data-rw-button],[role=tab]){text-transform:uppercase}"
    "h1{text-shadow:3px 3px var(--rw-color-secondary)}"
    # Buttons are blocks: lit from the top left, and from the other side while pressed.
    f":where([data-rw-button]:not([data-rw-button=ghost])){{box-shadow:{_WINDOW},inset -3px -3px rgb(0 0 0/.25)}}"
    f":where([data-rw-button=outline]){{box-shadow:{_WINDOW}}}"
    f":where([data-rw-button]:not([data-rw-button=ghost]):active){{box-shadow:{_WINDOW},inset 3px 3px rgb(0 0 0/.25)}}"
    f":where(input:not([type=checkbox],[type=radio]),select,textarea){{box-shadow:{_THIN_WINDOW}}}"
    "[aria-invalid=true]{--rw-color-border:var(--rw-color-danger)}"
    ":focus-visible{outline-width:3px;outline-offset:4px}"
    # The browser's own boxes are round and smooth. High contrast keeps them: it would take the marks away.
    "@media (forced-colors:none){"
    "input:is([type=checkbox],[type=radio]){appearance:none;display:inline-grid;place-content:center;flex:none;"
    f"width:20px!important;height:20px!important;background:var(--rw-color-surface);border:2px solid {_EDGE}}}"
    "input[type=radio]{width:16px!important;height:16px!important;margin:2px!important;border:0;"
    f"box-shadow:{_THIN_WINDOW}}}"
    "input:is(:checked,:indeterminate):is([type=checkbox],[type=radio])::before"
    '{content:"";width:8px;height:8px;background:var(--rw-color-primary)}'
    f"input[type=checkbox]:checked::before{{width:14px;height:12px;clip-path:{_CHECK_MARK}}}"
    "input[type=checkbox]:indeterminate::before{width:10px;height:4px;clip-path:none}"
    "input:is([type=checkbox],[type=radio]):disabled{opacity:.5}}"
    # The chosen tab is a solid block, and an arrow shows where one is in a menu.
    "[role=tab][aria-selected=true]{background:var(--rw-color-primary)!important;"
    "color:var(--rw-color-on-primary)!important}"
    "[role=menuitem]{position:relative;padding-left:28px!important}"
    '[role=menuitem]:is(:hover,:focus)::before{content:"\\25B6"/"";position:absolute;left:8px}'
    "dialog,[role=menu],[role=listbox],[data-toast],[data-rw-notice]{box-shadow:var(--rw-shadow-lg)!important}"
    "[role=menu],[role=listbox]{margin-top:12px!important}"
    "dialog::backdrop{background:repeating-conic-gradient(#000 0 25%,transparent 0 50%) 0 0/4px 4px}"
    # Progress is an energy bar.
    "@media (forced-colors:none){"
    f"progress{{appearance:none;height:14px;border:3px solid {_EDGE};background:var(--rw-color-surface)}}"
    "progress::-webkit-progress-bar{background:var(--rw-color-surface)}"
    "progress::-webkit-progress-value{background:repeating-linear-gradient(90deg,var(--rw-color-success) 0 6px,"
    "transparent 0 8px)}"
    "progress::-moz-progress-bar{background:repeating-linear-gradient(90deg,var(--rw-color-success) 0 6px,"
    "transparent 0 8px)}}"
    ".rw-skeleton{border-radius:0;animation-timing-function:steps(8);background-image:linear-gradient(90deg,"
    "var(--rw-color-surface-alt) 40%,var(--rw-color-secondary) 0 60%,var(--rw-color-surface-alt) 0)}"
    "html[data-rw-busy]::before{height:6px;animation-timing-function:steps(12)}"
)

EIGHT_BIT = Theme(
    name="8bit",
    light={
        "success_text": "#005800",
        "warning_text": "#6b3f00",
        "danger_text": "#8c1000",
        "primary": "#0040d8",
        "primary_hover": "#0030a0",
        "on_primary": "#fcfcfc",
        "secondary": "#fcd868",
        "secondary_hover": "#f8b800",
        "on_secondary": "#181818",
        "background": "#a4e4fc",
        "on_background": "#181818",
        "surface": "#fcfcfc",
        "surface_alt": "#e4ecf4",
        "on_surface": "#181818",
        "border": "#181818",
        "muted": "#505050",
        "danger": "#b80c00",
        "danger_hover": "#8c0800",
        "on_danger": "#fcfcfc",
        "success": "#00a800",
        "warning": "#f8b800",
        "focus": "#d800cc",
    },
    dark={
        "success_text": "#88f884",
        "warning_text": "#fcd868",
        "danger_text": "#fcb8a8",
        "primary": "#f8b800",
        "primary_hover": "#fcd868",
        "on_primary": "#181818",
        "secondary": "#2038c0",
        "secondary_hover": "#3050e0",
        "on_secondary": "#fcfcfc",
        "background": "#000000",
        "on_background": "#fcfcfc",
        "surface": "#10106c",
        "surface_alt": "#1c1c90",
        "on_surface": "#fcfcfc",
        "border": "#fcfcfc",
        "muted": "#b8c4f8",
        "danger": "#fc8068",
        "danger_hover": "#fca898",
        "on_danger": "#181818",
        "success": "#58d854",
        "warning": "#f8b800",
        "focus": "#3cbcfc",
    },
    space={**SPACE, "sm": "12px"},  # the frames of two neighbors are between them
    radius=dict.fromkeys(RADIUS, "0"),
    fonts={**FONTS, "body": FONTS["mono"], "heading": FONTS["mono"]},
    shadows={**dict.fromkeys(SHADOWS, _WINDOW), "lg": f"{_WINDOW}, 9px 9px rgb(0 0 0 / 0.35)"},
    motion="0ms",
    rules=_EIGHT_BIT_RULES,
)

# The internet's memory of the eighties: a striped sun that sets behind a grid, windows with title bars, chrome titles.
# Pastel by day, neon by night. Text may lie on any part of the scene, so by night the sun is dim. Nothing moves.
# Colors of its own: "sky" is the light around the sun, "sun" and "dusk" its top and bottom, "grid" the lines of the
# floor, "neon" the end of each gradient that starts at "primary", "echo" a title's edge, "glow" and "bevel" light.
_GRADIENT = "linear-gradient(90deg,var(--rw-color-primary),var(--rw-color-neon))"
_BEVEL = "inset 1px 1px var(--rw-color-bevel), inset -1px -1px rgb(0 0 0 / 0.2)"


def _above_horizon(radii: float) -> str:
    """A height in the scene, in radii of the sun; the horizon is 24% of the window above its lower edge."""
    return f"calc(76vh - {radii:.4g}*var(--sun))"


_SUN_STRIPES = ",".join(  # each lower than the last, and thicker
    f"transparent 0 {_above_horizon(top)},var(--rw-color-sky) 0 {_above_horizon(top - height)}"
    for top, height in ((0.91, 0.02), (0.76, 0.03), (0.61, 0.045), (0.46, 0.06), (0.31, 0.08), (0.16, 0.1))
)
# The floor in true perspective, 100 high: lines that run away meet at the horizon, and those across lie at 1/distance
# below it. It is a mask, so that the lines have a color of the theme.
_FLOOR_LINES = "".join(
    [f"M0 0l{40 * column} 100" for column in range(-24, 25)]
    + [f"M-800 {100 / (1.1 + 0.4 * row):.3g}h1600" for row in range(12)]
)
_FLOOR = (
    "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='-800 0 1600 100' "
    f"preserveAspectRatio='xMidYMin slice'%3E%3Cpath d='{_FLOOR_LINES}' stroke='%23000'/%3E%3C/svg%3E\")"
)
_VAPORWAVE_RULES = (
    "h1,h2{letter-spacing:.08em}h1{text-transform:uppercase}"
    "::selection{background:var(--rw-color-primary);color:var(--rw-color-on-primary)}"
    # Buttons and windows have edges that catch the light.
    f":where([data-rw-button]:not([data-rw-button=ghost])){{box-shadow:{_BEVEL}}}"
    ":where([data-rw-button]:not([data-rw-button=ghost]):active){box-shadow:inset 2px 2px rgb(0 0 0/.3)}"
    "[data-rw-button=primary]{background-image:linear-gradient(90deg,transparent,var(--rw-color-neon))!important}"
    "@media (hover:hover){[data-rw-button]:not([data-rw-button=ghost],:disabled):hover"
    f"{{box-shadow:{_BEVEL},0 0 20px var(--rw-color-glow)}}}}"
    "dialog,[role=menu],[role=listbox],[data-toast],[data-rw-notice]{box-shadow:var(--rw-shadow-lg)!important}"
    # High contrast takes gradients away, but not the colors of the text that lies on them.
    "@media (forced-colors:none){"
    # From the front to the back: the light on the horizon, the floor, the sky with a round hole, the stripes, the sun.
    'body::before,body::after{content:"";position:fixed;z-index:-1;inset:0;--sun:min(33vh,42vw)}'
    "body::before{background:linear-gradient(var(--rw-color-grid),var(--rw-color-background) 25%)"
    " 0 100%/100% 24vh no-repeat,"
    f"radial-gradient(circle at 50% {_above_horizon(0.8)},transparent var(--sun),"
    "var(--rw-color-sky) calc(var(--sun) + 1px),var(--rw-color-background) calc(var(--sun)*2.4)),"
    f"linear-gradient({_SUN_STRIPES},transparent 0),"
    f"linear-gradient(var(--rw-color-sun) {_above_horizon(1.8)},var(--rw-color-dusk) 76vh)}}"
    f"body::after{{top:76vh;background:var(--rw-color-grid);mask:{_FLOOR} 0 0/100% 100%}}"
    ":where(h1:not([data-rw-titled]>*)){color:transparent;-webkit-background-clip:text;background-clip:text;"
    "background-image:linear-gradient(var(--rw-color-neon) 25%,var(--rw-color-primary) 75%);"
    "filter:drop-shadow(.05em .05em var(--rw-color-echo))}"
    # A title bar is as wide as its card, whatever the card's padding: it is as large as the card, cut by the title.
    ":where([data-rw-titled]){position:relative}[data-rw-titled]{padding-top:0!important}"
    "[data-rw-titled]>:first-child{padding:.5rem 0;clip-path:inset(0 -100vmax);background:var(--rw-color-primary);"
    "color:var(--rw-color-on-primary)}"
    f'[data-rw-titled]>:first-child::before{{content:"";position:absolute;z-index:-1;inset:0;background:{_GRADIENT}}}'
    '[data-rw-titled]>[id]:first-child::after{content:"\\2591\\2592\\2593"/"";float:right}'
    "[data-rw-titled]>:first-child>[data-rw-button]{color:inherit!important;background:none!important;"
    f"box-shadow:{_BEVEL}}}[data-rw-titled]>:first-child :focus-visible{{outline-color:currentColor}}"
    "progress{appearance:none;height:12px;border:0;background:var(--rw-color-surface-alt);"
    "box-shadow:inset 1px 1px rgb(0 0 0/.3),inset -1px -1px var(--rw-color-bevel)}"
    "progress::-webkit-progress-bar{background:none}"
    f"progress::-webkit-progress-value{{background:{_GRADIENT}}}progress::-moz-progress-bar{{background:{_GRADIENT}}}}}"
)
_AVANT_GARDE = '"Century Gothic", Futura, "Avenir Next", "URW Gothic", "Trebuchet MS", sans-serif'

VAPORWAVE = Theme(
    name="vaporwave",
    light={
        "success_text": "#00573a",
        "warning_text": "#7a4300",
        "danger_text": "#96102e",
        "primary": "#a3148f",
        "primary_hover": "#820d72",
        "on_primary": "#ffffff",
        "secondary": "#b9f0ff",
        "secondary_hover": "#93e6ff",
        "on_secondary": "#14486b",
        "background": "#ffe3f6",
        "on_background": "#2c1650",
        "surface": "#fffaff",
        "surface_alt": "#f3e8ff",
        "on_surface": "#2c1650",
        "border": "#c79be6",
        "muted": "#5c4682",
        "danger": "#b0102f",
        "danger_hover": "#8f0a25",
        "on_danger": "#ffffff",
        "success": "#00a86b",
        "warning": "#e08a00",
        "focus": "#0084b8",
        "neon": "#1f5fc4",
        "sky": "#bdeeff",
        "sun": "#fff09c",
        "dusk": "#ffc0e4",
        "grid": "#9be4fb",
        "echo": "#8fe3ff",
        "glow": "rgb(185 103 255 / 0.4)",
        "bevel": "rgb(255 255 255 / 0.7)",
    },
    dark={
        "success_text": "#8dffd0",
        "warning_text": "#fff3a3",
        "danger_text": "#ffc0cd",
        "primary": "#ff8ad8",
        "primary_hover": "#ffa9e2",
        "on_primary": "#1d0b33",
        "secondary": "#35208a",
        "secondary_hover": "#4730a8",
        "on_secondary": "#8fe9ff",
        "background": "#12082a",
        "on_background": "#f6eeff",
        "surface": "#1f0f42",
        "surface_alt": "#2b1759",
        "on_surface": "#f6eeff",
        "border": "#7a45d0",
        "muted": "#c4b0ea",
        "danger": "#ff8a9f",
        "danger_hover": "#ffb0be",
        "on_danger": "#24030d",
        "success": "#05ffa1",
        "warning": "#ffd166",
        "focus": "#01cdfe",
        "neon": "#5fd8ff",
        "sky": "#3f1260",
        "sun": "#78165a",
        "dusk": "#5b1a86",
        "grid": "#711870",
        "echo": "#7a1fd0",
        "glow": "rgb(255 113 206 / 0.4)",
        "bevel": "rgb(255 255 255 / 0.3)",
    },
    radius={**dict.fromkeys(RADIUS, "0"), "full": RADIUS["full"]},
    fonts={**FONTS, "body": 'Tahoma, Verdana, "DejaVu Sans", sans-serif', "heading": _AVANT_GARDE},
    shadows={
        "none": "none",
        "sm": f"{_BEVEL}, 0 0 24px var(--rw-color-glow)",
        "md": f"{_BEVEL}, 0 0 32px var(--rw-color-glow)",
        "lg": f"{_BEVEL}, 0 0 44px var(--rw-color-glow), 0 12px 32px rgb(0 0 0 / 0.25)",
    },
    motion="240ms",
    rules=_VAPORWAVE_RULES,
)

PRESETS: dict[str, Theme] = {
    t.name: t for t in (MODERN, MINIMAL, SOFT, PROFESSIONAL, RETRO, EINK, EIGHT_BIT, VAPORWAVE)
}


def get_theme(theme: str | Theme) -> Theme:
    """The ``Theme`` for a preset name; a ``Theme`` is returned as it is.

    Raises ``ValueError`` for an unknown name.
    """
    if isinstance(theme, Theme):
        return theme
    try:
        return PRESETS[theme]
    except KeyError:
        raise ValueError(f"unknown theme {theme!r}; presets: {sorted(PRESETS)}") from None
