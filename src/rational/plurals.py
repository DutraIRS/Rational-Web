"""Plural categories by each language's rules (Unicode CLDR): ``zero``, ``one``, ``two``, ``few``, ``many``, ``other``.

    plural_category("en", 1)          # "one"
    plural_category("ru", 22)         # "few"
    plural_category("ar", 11)         # "many"
    plural_category("fr", 1.5)        # "one"
    plural_category("en", Decimal("1.0"))  # "other": "1.0" is not "1"
    ordinal_category("en", 22)        # "two": "22nd"

:class:`~rational.i18n.I18n` uses this to choose ``key.one``, ``key.few`` and the rest from ``count``. The
rules are in :mod:`rational._plural_rules`, generated from the CLDR data, so no other package is needed.

Which decimals count
--------------------

The rules look at the number's *visible* digits: "1" and "1.0" are different (English says "1 day" and "1.0 days").
Rational counts the digits the number prints with:

* an ``int`` has none;
* a ``Decimal`` has the ones of its exponent (``Decimal("1.50")`` shows two, ``Decimal("1E+2")`` none);
* a ``float`` has those of its shortest round-trip text, ``repr(x)``: ``1.5`` shows one, ``2.0`` shows one
  (as ``f"{2.0}"`` prints it), ``1e-05`` shows five. A float is never padded: to say "1.50", pass ``Decimal("1.50")``.

Not a number (``nan``, ``inf``) is ``other``. The sign is ignored.
"""

from __future__ import annotations

import functools
from decimal import Decimal
from typing import NamedTuple

from ._plural_rules import LANGUAGES, ORDINAL_LANGUAGES, ORDINAL_RULES, RULES, Number


class Operands(NamedTuple):
    """The plural operands of UTS #35 for one number."""

    n: Number  # the absolute value
    i: int  # its integer digits
    v: int  # visible fraction digits, with trailing zeros
    w: int  # visible fraction digits, without trailing zeros
    f: int  # the visible fraction digits as an integer, with trailing zeros
    t: int  # the same, without trailing zeros
    e: int  # the compact decimal exponent (``c`` in UTS #35 is the same)


def _decimal(number: float | Decimal) -> Decimal:
    if isinstance(number, Decimal):
        return number
    if isinstance(number, float):
        return Decimal(repr(number))  # the digits it prints with, not its binary expansion
    return Decimal(number)


def operands(number: float | Decimal, exponent: int = 0) -> Operands | None:
    """The plural operands of ``number``, or ``None`` if it is not a finite number.

    ``exponent`` is the compact decimal exponent: ``operands(1.2, 6)`` describes "1.2 million" (n is 1200000,
    e is 6). In today's CLDR data only ``e`` matters for such a number.
    """
    if isinstance(number, int) and not exponent:
        n = abs(number)
        return Operands(n, n, 0, 0, 0, 0, 0)
    value = abs(_decimal(number))
    if not value.is_finite():
        return None
    if exponent:
        value = value.scaleb(exponent)
    power = value.as_tuple().exponent
    assert isinstance(power, int)  # finite
    whole = int(value)
    if power >= 0:
        return Operands(whole, whole, 0, 0, 0, 0, exponent)
    v = -power
    f = int(value.scaleb(v)) - whole * 10**v
    shown = str(f).zfill(v).rstrip("0")
    return Operands(value, whole, v, len(shown), f, int(shown or 0), exponent)


@functools.lru_cache(maxsize=512)
def _rules_for(tag: str, ordinal: bool = False) -> int | None:
    """The index of the rules for a language tag (``pt-BR``, ``zh-Hant``): the tag, then shorter ones."""
    table = ORDINAL_LANGUAGES if ordinal else LANGUAGES
    parts = tag.lower().replace("_", "-").split("-")
    while parts:
        found = table.get("-".join(parts))
        if found is not None:
            return found
        parts.pop()
    return None


def plural_category(locale: str, number: float | Decimal, exponent: int = 0) -> str:
    """The plural category of ``number`` in ``locale``'s language: ``"one"``, ``"few"``, ``"other"``...

    A language CLDR does not list has only ``other``. See the module's notes for how a float's decimals
    are counted. ``exponent`` is as in :func:`operands`.
    """
    index = _rules_for(locale)
    found = operands(number, exponent)
    if index is None or found is None:
        return "other"
    return RULES[index](*found)


def ordinal_category(locale: str, number: int) -> str:
    """The ordinal category of a whole ``number`` in ``locale``'s language, the form of "1st", "2nd", "3rd".

    ``ordinal_category("en", 22)`` is ``"two"`` ("22nd"), ``ordinal_category("en", 13)`` is ``"other"``
    ("13th"). A language CLDR lists no ordinal rules for has only ``other``.
    """
    index = _rules_for(locale, ordinal=True)
    found = operands(number)
    if index is None or found is None:
        return "other"
    return ORDINAL_RULES[index](*found)
