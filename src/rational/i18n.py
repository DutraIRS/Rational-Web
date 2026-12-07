"""Internationalization: message catalogs, locale negotiation and plurals by CLDR rules.

    app = App(i18n=I18n({"en": {"hello": "Hello, {name}!"}, "pt": {"hello": "Olá, {name}!"}}))

    self.t("hello", name="Ada")          # inside a component
    ctx.t("items", count=3)              # anywhere a Context is available

Plural forms use dotted suffixes (``items.one``, ``items.few``, ``items.other``...) and are chosen from the
``count`` parameter by the language's CLDR rules (:mod:`rational.plurals`); an exact ``.zero``, ``.one`` or
``.two`` for 0, 1 or 2 wins over them. An ``ordinal`` parameter chooses them by the language's ordinal rules
instead ("1st", "2nd", "3rd": ``place.one``, ``place.two``, ``place.few``, ``place.other`` in English).

The locale comes from the ``rw_lang`` cookie, then the ``Accept-Language`` header, then the default. Switch
it from the browser with ``js.set_locale("pt")``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from .formatting import localized
from .plurals import operands, ordinal_category, plural_category

LANG_COOKIE = "rw_lang"


def _plural_template(catalog: Mapping[str, str], tag: str, key: str, count: float | Decimal) -> str | None:
    """The text for ``count`` under ``key``: an exact ``.zero``, ``.one`` or ``.two``, then the language's category."""
    shown = operands(count)
    exact = shown is not None and shown.v == 0  # "1.0" shows a decimal: it is not the exact count 1
    names = [name for name, value in (("zero", 0), ("one", 1), ("two", 2)) if exact and count == value]
    names += [plural_category(tag, count), "other"]
    template = None
    for name in dict.fromkeys(names):
        template = catalog.get(f"{key}.{name}")
        if template:
            break
    return template if template is not None else catalog.get(key)


def _template(catalog: Mapping[str, str], tag: str, key: str, params: Mapping[str, Any]) -> str | None:
    """The text for ``key``: the form for ``count`` (cardinal) or ``ordinal`` if one is given, else the key's own."""
    count, ordinal = params.get("count"), params.get("ordinal")
    if isinstance(count, int | float | Decimal):
        return _plural_template(catalog, tag, key, count)
    if isinstance(ordinal, int) and not isinstance(ordinal, bool):
        for name in dict.fromkeys((ordinal_category(tag, ordinal), "other")):
            template = catalog.get(f"{key}.{name}")
            if template:
                return template
    return catalog.get(key)


class _Missing(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


class I18n:
    """Message catalogs keyed by language tag (``"en"``, ``"pt-BR"``)."""

    def __init__(
        self,
        catalogs: Mapping[str, Mapping[str, str]],
        default: str | None = None,
        *,
        browser: Literal["visitor", "all"] = "visitor",
    ) -> None:
        """``browser``: the catalogs a page gives the browser when a client component on it translates.
        ``"visitor"`` sends the visitor's language (with its fallbacks); ``"all"`` sends every catalog, and the
        browser then picks the language itself, as the server would, so a static export speaks them all."""
        if not catalogs:
            raise ValueError("I18n needs at least one catalog")
        if browser not in ("visitor", "all"):
            raise ValueError(f"browser must be 'visitor' or 'all', not {browser!r}")
        self.catalogs = {tag.lower(): dict(messages) for tag, messages in catalogs.items()}
        self.default = (default or next(iter(catalogs))).lower()
        self.browser = browser
        if self.default not in self.catalogs:
            raise ValueError(f"default locale {self.default!r} has no catalog")

    @classmethod
    def from_directory(
        cls, path: str | Path, default: str | None = None, *, browser: Literal["visitor", "all"] = "visitor"
    ) -> I18n:
        """Load ``<dir>/<tag>.json`` files (flat ``{"key": "message"}`` objects)."""
        files = sorted(p for p in Path(path).iterdir() if p.suffix.lower() == ".json")  # PT.JSON too, on any OS
        catalogs = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in files}
        return cls(catalogs, default, browser=browser)

    def chain(self, locale: str) -> list[str]:
        """The catalogs a lookup in ``locale`` tries, in order: its own, its language's, the default's."""
        return [tag for tag in dict.fromkeys((locale, locale.split("-")[0], self.default)) if tag in self.catalogs]

    def bundle(self, locale: str) -> dict[str, Any]:
        """What the browser needs to translate in ``locale`` as :meth:`translate` does (see ``browser``)."""
        tags = list(self.catalogs) if self.browser == "all" else self.chain(locale)
        return {
            "locale": locale,
            "default": self.default,
            "all": self.browser == "all",
            "catalogs": {tag: self.catalogs[tag] for tag in tags},
        }

    @property
    def locales(self) -> list[str]:
        """The locale tags that have a catalog."""
        return list(self.catalogs)

    def resolve(self, tag: str | None) -> str | None:
        """The supported locale best matching ``tag`` (exact, then language-only), or ``None``."""
        if not tag:
            return None
        tag = tag.lower().replace("_", "-")
        if tag in self.catalogs:
            return tag
        base = tag.split("-")[0]
        if base in self.catalogs:
            return base
        return next((known for known in self.catalogs if known.split("-")[0] == base), None)

    def negotiate(self, cookie: str | None, accept_language: str | None) -> str:
        """The locale for a request: the cookie's, else the best match in ``Accept-Language``, else the default."""
        chosen = self.resolve(cookie)
        if chosen:
            return chosen
        ranked: list[tuple[float, str]] = []
        for part in (accept_language or "").split(","):
            tag, _, params = part.strip().partition(";")
            quality = 1.0
            if params.strip().startswith("q="):
                try:
                    quality = float(params.strip()[2:])
                except ValueError:
                    quality = 0.0
            if tag and quality > 0:
                ranked.append((quality, tag))
        for _quality, tag in sorted(ranked, key=lambda item: -item[0]):
            chosen = self.resolve(tag)
            if chosen:
                return chosen
        return self.default

    def translate(self, locale: str, key: str, **params: Any) -> str:
        """The message for ``key`` in ``locale`` (falling back to the default, then to the key)."""
        found = self.lookup(locale, key, params)
        return key if found is None else found

    def lookup(self, locale: str, key: str, params: Mapping[str, Any]) -> str | None:
        """Like :meth:`translate`, but ``None`` when no catalog (``locale``'s, its language's, the default) has ``key``.

        The framework's own messages use it: a key the app did not translate keeps its English text.
        """
        for tag in self.chain(locale):
            template = _template(self.catalogs[tag], tag, key, params)
            if template is not None:
                try:
                    return template.format_map(_Missing({k: localized(v, locale) for k, v in params.items()}))
                except (ValueError, IndexError, AttributeError):
                    return template
        return None
