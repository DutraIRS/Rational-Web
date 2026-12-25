"""Progressive web apps: a manifest, so the app can be installed, and a service worker with an offline page.

::

    Pwa(app, name="Notes", icons=[Icon("/static/icon-192.png", "192x192"), Icon("/static/icon-512.png", "512x512")])

Every page then links ``/manifest.webmanifest``, says its theme colour and registers ``/sw.js``. Browsers
offer to install the app, which then opens in its own window. When the network cannot be reached, a page
that is opened shows an offline page, in the visitor's language, instead of the browser's error.

The service worker keeps only the offline page, its stylesheet and the files listed in ``precache``. Pages,
events and API calls always go to the server: nothing personal is kept on the device, and a new version of
the app is seen at once.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import resources
from typing import TYPE_CHECKING, Any, Literal

from fastapi import Request, Response
from fastapi.responses import HTMLResponse

from .context import Context
from .document import render_document
from .http import READS, base_path
from .messages import Message
from .rendering.html import escape_attr, escape_text

if TYPE_CHECKING:
    from .app import App

MANIFEST_PATH = "/manifest.webmanifest"
WORKER_PATH = "/sw.js"
SCRIPT_PATH = "/_rational/pwa.js"
OFFLINE_PATH = "/_rational/offline.html"
NO_CACHE = {"Cache-Control": "no-cache"}
IMMUTABLE = {"Cache-Control": "public, max-age=31536000, immutable"}

Display = Literal["standalone", "fullscreen", "minimal-ui", "browser"]


@dataclass(frozen=True)
class Icon:
    """An icon of the installed app: its URL, ``sizes`` (``"192x192"``, or ``"any"`` for an SVG), and its
    ``type`` (guessed from the extension when left out). ``purpose="maskable"`` marks an icon with room
    around it, which Android crops to its own shape."""

    src: str
    sizes: str = "any"
    type: str | None = None
    purpose: str | None = None

    def as_json(self) -> dict[str, str]:
        """The icon as the manifest lists it, its URL relative to the manifest."""
        types = {".png": "image/png", ".svg": "image/svg+xml", ".webp": "image/webp", ".ico": "image/x-icon"}
        guessed = next((t for ext, t in types.items() if self.src.lower().endswith(ext)), None)
        entry = {"src": _relative(self.src), "sizes": self.sizes, "type": self.type or guessed}
        if self.purpose:
            entry["purpose"] = self.purpose
        return {k: v for k, v in entry.items() if v}


class Pwa:
    """Makes ``app`` installable and gives it an offline page.

    ``name`` is shown when the app is installed (default: the app's title) and ``short_name`` under its icon.
    ``icons`` should include a 192 and a 512 pixel PNG: Chrome offers to install only with both.
    ``theme_color`` colours the window's title bar and ``background_color`` the screen shown as the app
    starts; both default to the theme's background. ``start_url`` is the page the app opens on, and
    ``display`` how much of the browser it shows. ``precache`` lists more files to keep for offline use,
    such as an image of the offline page: give versioned URLs, as the worker keeps each until the list
    changes.

    Raises:
        ValueError: a URL in ``icons``, ``start_url`` or ``precache`` points at another site.
    """

    def __init__(
        self,
        app: App,
        *,
        name: str | None = None,
        short_name: str | None = None,
        description: str | None = None,
        icons: Sequence[Icon] = (),
        theme_color: str | None = None,
        background_color: str | None = None,
        start_url: str = "/",
        display: Display = "standalone",
        precache: Sequence[str] = (),
    ) -> None:
        for url in (start_url, *(icon.src for icon in icons), *precache):
            if not url.startswith("/") or url.startswith("//"):
                raise ValueError(f"{url!r}: give a path on this site, starting with '/'")
        colors = (app.theme.dark if app.theme_mode == "dark" else app.theme.light) if app.theme else {}
        self.app = app
        self.name = name or app.title
        self.short_name = short_name or self.name
        self.description = description
        self.icons = tuple(icons)
        self.own_color = theme_color is not None
        self.theme_color = theme_color or colors.get("background")
        self.background_color = background_color or colors.get("background")
        self.start_url = start_url
        self.display = display
        self.precache = tuple(precache)
        static = resources.files("rational").joinpath("static")
        self.script = static.joinpath("pwa.js").read_text("utf-8")
        self.script_src = f"{SCRIPT_PATH}?v={digest(self.script)}"
        self.worker_code = static.joinpath("sw.js").read_text("utf-8")
        app.pwa = self
        routes = (
            (MANIFEST_PATH, self.manifest),
            (WORKER_PATH, self.worker),
            (SCRIPT_PATH, self.registration),
            (OFFLINE_PATH, self.offline),
        )
        for path, endpoint in routes:
            app.fastapi.add_api_route(path, endpoint, methods=[*READS], include_in_schema=False)
        app.exported_files += [path for path, _ in routes]

    def head(self, nonce: str | None, base: str) -> str:
        """The tags every page gets: the manifest link, the theme colour and the worker's registration."""
        tags = [f'<link rel="manifest" href="{escape_attr(base + MANIFEST_PATH)}">']
        theme = self.app.theme
        if theme is not None and not self.own_color and self.app.theme_mode == "system":
            for mode, colors in (("light", theme.light), ("dark", theme.dark)):  # follows the visitor's mode
                media = f"(prefers-color-scheme: {mode})"
                tags.append(f'<meta name="theme-color" media="{media}" content="{escape_attr(colors["background"])}">')
        elif self.theme_color:
            tags.append(f'<meta name="theme-color" content="{escape_attr(self.theme_color)}">')
        nonce_attr = f' nonce="{escape_attr(nonce)}"' if nonce else ""
        sw = escape_attr(base + WORKER_PATH)
        tags.append(f'<script src="{escape_attr(base + self.script_src)}" data-sw="{sw}" defer{nonce_attr}></script>')
        return "".join(tags)

    def manifest_json(self, lang: str) -> dict[str, Any]:
        """The web app manifest. Its URLs are relative to it, so it works under any root path."""
        data: dict[str, Any] = {
            "name": self.name,
            "short_name": self.short_name,
            "description": self.description,
            "lang": lang,
            "start_url": _relative(self.start_url),
            "scope": "./",
            "display": self.display,
            "theme_color": self.theme_color,
            "background_color": self.background_color,
            "icons": [icon.as_json() for icon in self.icons],
        }
        return {k: v for k, v in data.items() if v not in (None, [])}

    def worker_config(self) -> dict[str, Any]:
        """What the worker keeps, and the name of its cache: it changes, and old files go, when they do."""
        files = [_relative(OFFLINE_PATH)]
        if self.app.theme_href:
            files.append(_relative(self.app.theme_href))
        files += [_relative(url) for url in self.precache]
        config: dict[str, Any] = {"offline": files[0], "precache": files[1:]}
        if self.icons:
            config["icon"] = _relative(self.icons[0].src)  # shown with push notifications
        config["cache"] = digest(json.dumps(config, sort_keys=True) + self.worker_code)
        return config

    async def manifest(self, request: Request) -> Response:
        """``/manifest.webmanifest``."""
        body = json.dumps(self.manifest_json(Context(self.app, request).locale), ensure_ascii=False)
        return Response(body, media_type="application/manifest+json", headers=NO_CACHE)

    async def worker(self) -> Response:
        """``/sw.js``: never cached by the browser, so a new version of the app is found on the next visit."""
        code = f"self.RW_PWA = {json.dumps(self.worker_config())};\n{self.worker_code}"
        return Response(code, media_type="text/javascript", headers=NO_CACHE)

    async def registration(self) -> Response:
        """``/_rational/pwa.js``: cached for good, as its URL carries a digest of it."""
        return Response(self.script, media_type="text/javascript", headers=IMMUTABLE)

    async def offline(self, request: Request) -> Response:
        """The page shown when the network cannot be reached, in the language of whoever installed the worker."""
        ctx = Context(self.app, request)
        base = base_path(request)
        title = escape_text(ctx.localize(Message("rw.pwa.offline")))
        retry = escape_text(ctx.localize(Message("rw.pwa.retry")))
        body = (
            '<main style="max-width:560px;margin:15vh auto;padding:0 16px">'
            f'<h1 style="margin:0 0 16px">{title}</h1>'
            f'<a href="">{retry}</a>'  # the address the visitor asked for: here, the offline page stands in for it
            "</main>"
        )
        nonce = secrets.token_urlsafe(16) if self.app.csp else None
        html = render_document(
            body=body,
            title=f"{ctx.localize(Message('rw.pwa.offline'))} · {self.app.title}",
            lang=ctx.locale,
            theme_href=base + self.app.theme_href if self.app.theme_href else None,
            page_css="",
            data_theme=self.app.data_theme(request),
            nonce=nonce,
            favicon=False,
        )
        response = HTMLResponse(html, headers=NO_CACHE)
        self.app.apply_csp(response, nonce, inline_styles=True)
        return response


def digest(text: str) -> str:
    """A short digest of ``text``, for URLs and cache names that change when it does."""
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def _relative(path: str) -> str:
    """A path on this site, relative to the site's root: the manifest and the worker live there."""
    return "./" + path.lstrip("/") if path != "/" else "./"
