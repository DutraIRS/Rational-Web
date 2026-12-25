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

PRESETS: dict[str, Theme] = {t.name: t for t in (MODERN, MINIMAL, SOFT, PROFESSIONAL, RETRO, EINK)}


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
