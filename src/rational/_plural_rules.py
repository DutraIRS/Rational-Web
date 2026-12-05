"""Plural rules of every language in Unicode CLDR 47: generated, do not edit.

Run ``python scripts/generate_plural_rules.py`` to regenerate this module from the CLDR data in
``scripts/cldr/plurals.json``. The rules are those of ``supplemental/plurals.json`` (cardinal numbers),
written as Python. ``LANGUAGES`` maps a lowercase language tag to the index of its function in ``RULES``;
a function takes the plural operands of UTS #35 (``n i v w f t e``) and returns the category.

The Unicode data this module is derived from comes with this notice:

UNICODE LICENSE V3

COPYRIGHT AND PERMISSION NOTICE

Copyright © 1991-2025 Unicode, Inc.

NOTICE TO USER: Carefully read the following legal agreement. BY
DOWNLOADING, INSTALLING, COPYING OR OTHERWISE USING DATA FILES, AND/OR
SOFTWARE, YOU UNEQUIVOCALLY ACCEPT, AND AGREE TO BE BOUND BY, ALL OF THE
TERMS AND CONDITIONS OF THIS AGREEMENT. IF YOU DO NOT AGREE, DO NOT
DOWNLOAD, INSTALL, COPY, DISTRIBUTE OR USE THE DATA FILES OR SOFTWARE.

Permission is hereby granted, free of charge, to any person obtaining a
copy of data files and any associated documentation (the "Data Files") or
software and any associated documentation (the "Software") to deal in the
Data Files or Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, and/or sell
copies of the Data Files or Software, and to permit persons to whom the
Data Files or Software are furnished to do so, provided that either (a)
this copyright and permission notice appear with all copies of the Data
Files or Software, or (b) this copyright and permission notice appear in
associated Documentation.

THE DATA FILES AND SOFTWARE ARE PROVIDED "AS IS", WITHOUT WARRANTY OF ANY
KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT OF
THIRD PARTY RIGHTS.

IN NO EVENT SHALL THE COPYRIGHT HOLDER OR HOLDERS INCLUDED IN THIS NOTICE
BE LIABLE FOR ANY CLAIM, OR ANY SPECIAL INDIRECT OR CONSEQUENTIAL DAMAGES,
OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION,
ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THE DATA
FILES OR SOFTWARE.

Except as contained in this notice, the name of a copyright holder shall
not be used in advertising or otherwise to promote the sale, use or other
dealings in these Data Files or Software without prior written
authorization of the copyright holder.

SPDX-License-Identifier: Unicode-3.0
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

Number = int | Decimal


def _between(x: Number, low: int, high: int) -> bool:
    """``x = low..high`` in the rule language: a whole number within the range."""
    return low <= x <= high and x == int(x)


def _rules_0(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n = 1
    if n == 1:
        return "one"
    return "other"


def _rules_1(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n = 0..1
    if _between(n, 0, 1):
        return "one"
    return "other"


def _rules_2(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: i = 0 or n = 1
    if i == 0 or n == 1:
        return "one"
    return "other"


def _rules_3(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # zero: n = 0
    # one: n = 1
    # two: n = 2
    # few: n % 100 = 3..10
    # many: n % 100 = 11..99
    if n == 0:
        return "zero"
    if n == 1:
        return "one"
    if n == 2:
        return "two"
    if _between(n % 100, 3, 10):
        return "few"
    if _between(n % 100, 11, 99):
        return "many"
    return "other"


def _rules_4(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: i = 1 and v = 0
    if i == 1 and v == 0:
        return "one"
    return "other"


def _rules_5(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n % 10 = 1 and n % 100 != 11
    # few: n % 10 = 2..4 and n % 100 != 12..14
    # many: n % 10 = 0 or n % 10 = 5..9 or n % 100 = 11..14
    if n % 10 == 1 and n % 100 != 11:
        return "one"
    if _between(n % 10, 2, 4) and not _between(n % 100, 12, 14):
        return "few"
    if n % 10 == 0 or _between(n % 10, 5, 9) or _between(n % 100, 11, 14):
        return "many"
    return "other"


def _rules_6(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # zero: n = 0
    # one: n = 1
    if n == 0:
        return "zero"
    if n == 1:
        return "one"
    return "other"


def _rules_7(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    return "other"


def _rules_8(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n % 10 = 1 and n % 100 != 11,71,91
    # two: n % 10 = 2 and n % 100 != 12,72,92
    # few: n % 10 = 3..4,9 and n % 100 != 10..19,70..79,90..99
    # many: n != 0 and n % 1000000 = 0
    if n % 10 == 1 and n % 100 not in (11, 71, 91):
        return "one"
    if n % 10 == 2 and n % 100 not in (12, 72, 92):
        return "two"
    if (n % 10 == 9 or _between(n % 10, 3, 4)) and not (
        _between(n % 100, 10, 19) or _between(n % 100, 70, 79) or _between(n % 100, 90, 99)
    ):
        return "few"
    if n != 0 and n % 1000000 == 0:
        return "many"
    return "other"


def _rules_9(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: v = 0 and i % 10 = 1 and i % 100 != 11 or f % 10 = 1 and f % 100 != 11
    # few: v = 0 and i % 10 = 2..4 and i % 100 != 12..14 or f % 10 = 2..4 and f % 100 != 12..14
    if (v == 0 and i % 10 == 1 and i % 100 != 11) or (f % 10 == 1 and f % 100 != 11):
        return "one"
    if (v == 0 and _between(i % 10, 2, 4) and not _between(i % 100, 12, 14)) or (
        _between(f % 10, 2, 4) and not _between(f % 100, 12, 14)
    ):
        return "few"
    return "other"


def _rules_10(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: i = 1 and v = 0
    # many: e = 0 and i != 0 and i % 1000000 = 0 and v = 0 or e != 0..5
    if i == 1 and v == 0:
        return "one"
    if (e == 0 and i != 0 and i % 1000000 == 0 and v == 0) or not _between(e, 0, 5):
        return "many"
    return "other"


def _rules_11(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: v = 0 and i = 1,2,3 or v = 0 and i % 10 != 4,6,9 or v != 0 and f % 10 != 4,6,9
    if (v == 0 and i in (1, 2, 3)) or (v == 0 and i % 10 not in (4, 6, 9)) or (v != 0 and f % 10 not in (4, 6, 9)):
        return "one"
    return "other"


def _rules_12(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: i = 1 and v = 0
    # few: i = 2..4 and v = 0
    # many: v != 0
    if i == 1 and v == 0:
        return "one"
    if _between(i, 2, 4) and v == 0:
        return "few"
    if v != 0:
        return "many"
    return "other"


def _rules_13(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # zero: n = 0
    # one: n = 1
    # two: n = 2
    # few: n = 3
    # many: n = 6
    if n == 0:
        return "zero"
    if n == 1:
        return "one"
    if n == 2:
        return "two"
    if n == 3:
        return "few"
    if n == 6:
        return "many"
    return "other"


def _rules_14(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n = 1 or t != 0 and i = 0,1
    if n == 1 or (t != 0 and i in (0, 1)):
        return "one"
    return "other"


def _rules_15(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: v = 0 and i % 100 = 1 or f % 100 = 1
    # two: v = 0 and i % 100 = 2 or f % 100 = 2
    # few: v = 0 and i % 100 = 3..4 or f % 100 = 3..4
    if (v == 0 and i % 100 == 1) or f % 100 == 1:
        return "one"
    if (v == 0 and i % 100 == 2) or f % 100 == 2:
        return "two"
    if (v == 0 and _between(i % 100, 3, 4)) or _between(f % 100, 3, 4):
        return "few"
    return "other"


def _rules_16(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n = 1
    # many: e = 0 and i != 0 and i % 1000000 = 0 and v = 0 or e != 0..5
    if n == 1:
        return "one"
    if (e == 0 and i != 0 and i % 1000000 == 0 and v == 0) or not _between(e, 0, 5):
        return "many"
    return "other"


def _rules_17(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: i = 0,1
    if i in (0, 1):
        return "one"
    return "other"


def _rules_18(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: i = 0,1
    # many: e = 0 and i != 0 and i % 1000000 = 0 and v = 0 or e != 0..5
    if i in (0, 1):
        return "one"
    if (e == 0 and i != 0 and i % 1000000 == 0 and v == 0) or not _between(e, 0, 5):
        return "many"
    return "other"


def _rules_19(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n = 1
    # two: n = 2
    # few: n = 3..6
    # many: n = 7..10
    if n == 1:
        return "one"
    if n == 2:
        return "two"
    if _between(n, 3, 6):
        return "few"
    if _between(n, 7, 10):
        return "many"
    return "other"


def _rules_20(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n = 1,11
    # two: n = 2,12
    # few: n = 3..10,13..19
    if n in (1, 11):
        return "one"
    if n in (2, 12):
        return "two"
    if _between(n, 3, 10) or _between(n, 13, 19):
        return "few"
    return "other"


def _rules_21(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: v = 0 and i % 10 = 1
    # two: v = 0 and i % 10 = 2
    # few: v = 0 and i % 100 = 0,20,40,60,80
    # many: v != 0
    if v == 0 and i % 10 == 1:
        return "one"
    if v == 0 and i % 10 == 2:
        return "two"
    if v == 0 and i % 100 in (0, 20, 40, 60, 80):
        return "few"
    if v != 0:
        return "many"
    return "other"


def _rules_22(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: i = 1 and v = 0 or i = 0 and v != 0
    # two: i = 2 and v = 0
    if (i == 1 and v == 0) or (i == 0 and v != 0):
        return "one"
    if i == 2 and v == 0:
        return "two"
    return "other"


def _rules_23(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: t = 0 and i % 10 = 1 and i % 100 != 11 or t % 10 = 1 and t % 100 != 11
    if (t == 0 and i % 10 == 1 and i % 100 != 11) or (t % 10 == 1 and t % 100 != 11):
        return "one"
    return "other"


def _rules_24(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n = 1
    # two: n = 2
    if n == 1:
        return "one"
    if n == 2:
        return "two"
    return "other"


def _rules_25(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # zero: n = 0
    # one: n = 1
    # two: n % 100 = 2,22,42,62,82 or n % 1000 = 0 and n % 100000 = 1000..20000,40000,60000,80000 or
    #     n != 0 and n % 1000000 = 100000
    # few: n % 100 = 3,23,43,63,83
    # many: n != 1 and n % 100 = 1,21,41,61,81
    if n == 0:
        return "zero"
    if n == 1:
        return "one"
    if (
        n % 100 in (2, 22, 42, 62, 82)
        or (n % 1000 == 0 and (n % 100000 in (40000, 60000, 80000) or _between(n % 100000, 1000, 20000)))
        or (n != 0 and n % 1000000 == 100000)
    ):
        return "two"
    if n % 100 in (3, 23, 43, 63, 83):
        return "few"
    if n != 1 and n % 100 in (1, 21, 41, 61, 81):
        return "many"
    return "other"


def _rules_26(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # zero: n = 0
    # one: i = 0,1 and n != 0
    if n == 0:
        return "zero"
    if i in (0, 1) and n != 0:
        return "one"
    return "other"


def _rules_27(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n % 10 = 1 and n % 100 != 11..19
    # few: n % 10 = 2..9 and n % 100 != 11..19
    # many: f != 0
    if n % 10 == 1 and not _between(n % 100, 11, 19):
        return "one"
    if _between(n % 10, 2, 9) and not _between(n % 100, 11, 19):
        return "few"
    if f != 0:
        return "many"
    return "other"


def _rules_28(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # zero: n % 10 = 0 or n % 100 = 11..19 or v = 2 and f % 100 = 11..19
    # one: n % 10 = 1 and n % 100 != 11 or v = 2 and f % 10 = 1 and f % 100 != 11 or v != 2 and f %
    #     10 = 1
    if n % 10 == 0 or _between(n % 100, 11, 19) or (v == 2 and _between(f % 100, 11, 19)):
        return "zero"
    if (n % 10 == 1 and n % 100 != 11) or (v == 2 and f % 10 == 1 and f % 100 != 11) or (v != 2 and f % 10 == 1):
        return "one"
    return "other"


def _rules_29(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: v = 0 and i % 10 = 1 and i % 100 != 11 or f % 10 = 1 and f % 100 != 11
    if (v == 0 and i % 10 == 1 and i % 100 != 11) or (f % 10 == 1 and f % 100 != 11):
        return "one"
    return "other"


def _rules_30(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: i = 1 and v = 0
    # few: v != 0 or n = 0 or n != 1 and n % 100 = 1..19
    if i == 1 and v == 0:
        return "one"
    if v != 0 or n == 0 or (n != 1 and _between(n % 100, 1, 19)):
        return "few"
    return "other"


def _rules_31(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n = 1
    # two: n = 2
    # few: n = 0 or n % 100 = 3..10
    # many: n % 100 = 11..19
    if n == 1:
        return "one"
    if n == 2:
        return "two"
    if n == 0 or _between(n % 100, 3, 10):
        return "few"
    if _between(n % 100, 11, 19):
        return "many"
    return "other"


def _rules_32(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: i = 1 and v = 0
    # few: v = 0 and i % 10 = 2..4 and i % 100 != 12..14
    # many: v = 0 and i != 1 and i % 10 = 0..1 or v = 0 and i % 10 = 5..9 or v = 0 and i % 100 =
    #     12..14
    if i == 1 and v == 0:
        return "one"
    if v == 0 and _between(i % 10, 2, 4) and not _between(i % 100, 12, 14):
        return "few"
    if (
        (v == 0 and i != 1 and _between(i % 10, 0, 1))
        or (v == 0 and _between(i % 10, 5, 9))
        or (v == 0 and _between(i % 100, 12, 14))
    ):
        return "many"
    return "other"


def _rules_33(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: i = 0..1
    # many: e = 0 and i != 0 and i % 1000000 = 0 and v = 0 or e != 0..5
    if _between(i, 0, 1):
        return "one"
    if (e == 0 and i != 0 and i % 1000000 == 0 and v == 0) or not _between(e, 0, 5):
        return "many"
    return "other"


def _rules_34(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: v = 0 and i % 10 = 1 and i % 100 != 11
    # few: v = 0 and i % 10 = 2..4 and i % 100 != 12..14
    # many: v = 0 and i % 10 = 0 or v = 0 and i % 10 = 5..9 or v = 0 and i % 100 = 11..14
    if v == 0 and i % 10 == 1 and i % 100 != 11:
        return "one"
    if v == 0 and _between(i % 10, 2, 4) and not _between(i % 100, 12, 14):
        return "few"
    if (v == 0 and i % 10 == 0) or (v == 0 and _between(i % 10, 5, 9)) or (v == 0 and _between(i % 100, 11, 14)):
        return "many"
    return "other"


def _rules_35(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: i = 0 or n = 1
    # few: n = 2..10
    if i == 0 or n == 1:
        return "one"
    if _between(n, 2, 10):
        return "few"
    return "other"


def _rules_36(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n = 0,1 or i = 0 and f = 1
    if n in (0, 1) or (i == 0 and f == 1):
        return "one"
    return "other"


def _rules_37(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: v = 0 and i % 100 = 1
    # two: v = 0 and i % 100 = 2
    # few: v = 0 and i % 100 = 3..4 or v != 0
    if v == 0 and i % 100 == 1:
        return "one"
    if v == 0 and i % 100 == 2:
        return "two"
    if (v == 0 and _between(i % 100, 3, 4)) or v != 0:
        return "few"
    return "other"


def _rules_38(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:
    # one: n = 0..1 or n = 11..99
    if _between(n, 0, 1) or _between(n, 11, 99):
        return "one"
    return "other"


RULES: tuple[Callable[[Number, int, int, int, int, int, int], str], ...] = (
    _rules_0,
    _rules_1,
    _rules_2,
    _rules_3,
    _rules_4,
    _rules_5,
    _rules_6,
    _rules_7,
    _rules_8,
    _rules_9,
    _rules_10,
    _rules_11,
    _rules_12,
    _rules_13,
    _rules_14,
    _rules_15,
    _rules_16,
    _rules_17,
    _rules_18,
    _rules_19,
    _rules_20,
    _rules_21,
    _rules_22,
    _rules_23,
    _rules_24,
    _rules_25,
    _rules_26,
    _rules_27,
    _rules_28,
    _rules_29,
    _rules_30,
    _rules_31,
    _rules_32,
    _rules_33,
    _rules_34,
    _rules_35,
    _rules_36,
    _rules_37,
    _rules_38,
)

LANGUAGES: dict[str, int] = {
    "af": 0,
    "ak": 1,
    "am": 2,
    "an": 0,
    "ar": 3,
    "ars": 3,
    "as": 2,
    "asa": 0,
    "ast": 4,
    "az": 0,
    "bal": 0,
    "be": 5,
    "bem": 0,
    "bez": 0,
    "bg": 0,
    "bho": 1,
    "blo": 6,
    "bm": 7,
    "bn": 2,
    "bo": 7,
    "br": 8,
    "brx": 0,
    "bs": 9,
    "ca": 10,
    "ce": 0,
    "ceb": 11,
    "cgg": 0,
    "chr": 0,
    "ckb": 0,
    "cs": 12,
    "csw": 1,
    "cy": 13,
    "da": 14,
    "de": 4,
    "doi": 2,
    "dsb": 15,
    "dv": 0,
    "dz": 7,
    "ee": 0,
    "el": 0,
    "en": 4,
    "eo": 0,
    "es": 16,
    "et": 4,
    "eu": 0,
    "fa": 2,
    "ff": 17,
    "fi": 4,
    "fil": 11,
    "fo": 0,
    "fr": 18,
    "fur": 0,
    "fy": 4,
    "ga": 19,
    "gd": 20,
    "gl": 4,
    "gsw": 0,
    "gu": 2,
    "guw": 1,
    "gv": 21,
    "ha": 0,
    "haw": 0,
    "he": 22,
    "hi": 2,
    "hnj": 7,
    "hr": 9,
    "hsb": 15,
    "hu": 0,
    "hy": 17,
    "ia": 4,
    "id": 7,
    "ig": 7,
    "ii": 7,
    "io": 4,
    "is": 23,
    "it": 10,
    "iu": 24,
    "ja": 7,
    "jbo": 7,
    "jgo": 0,
    "jmc": 0,
    "jv": 7,
    "jw": 7,
    "ka": 0,
    "kab": 17,
    "kaj": 0,
    "kcg": 0,
    "kde": 7,
    "kea": 7,
    "kk": 0,
    "kkj": 0,
    "kl": 0,
    "km": 7,
    "kn": 2,
    "ko": 7,
    "ks": 0,
    "ksb": 0,
    "ksh": 6,
    "ku": 0,
    "kw": 25,
    "ky": 0,
    "lag": 26,
    "lb": 0,
    "lg": 0,
    "lij": 4,
    "lkt": 7,
    "lld": 10,
    "ln": 1,
    "lo": 7,
    "lt": 27,
    "lv": 28,
    "mas": 0,
    "mg": 1,
    "mgo": 0,
    "mk": 29,
    "ml": 0,
    "mn": 0,
    "mo": 30,
    "mr": 0,
    "ms": 7,
    "mt": 31,
    "my": 7,
    "nah": 0,
    "naq": 24,
    "nb": 0,
    "nd": 0,
    "ne": 0,
    "nl": 4,
    "nn": 0,
    "nnh": 0,
    "no": 0,
    "nqo": 7,
    "nr": 0,
    "nso": 1,
    "ny": 0,
    "nyn": 0,
    "om": 0,
    "or": 0,
    "os": 0,
    "osa": 7,
    "pa": 1,
    "pap": 0,
    "pcm": 2,
    "pl": 32,
    "prg": 28,
    "ps": 0,
    "pt": 33,
    "pt-pt": 10,
    "rm": 0,
    "ro": 30,
    "rof": 0,
    "ru": 34,
    "rwk": 0,
    "sah": 7,
    "saq": 0,
    "sat": 24,
    "sc": 4,
    "scn": 10,
    "sd": 0,
    "sdh": 0,
    "se": 24,
    "seh": 0,
    "ses": 7,
    "sg": 7,
    "sh": 9,
    "shi": 35,
    "si": 36,
    "sk": 12,
    "sl": 37,
    "sma": 24,
    "smi": 24,
    "smj": 24,
    "smn": 24,
    "sms": 24,
    "sn": 0,
    "so": 0,
    "sq": 0,
    "sr": 9,
    "ss": 0,
    "ssy": 0,
    "st": 0,
    "su": 7,
    "sv": 4,
    "sw": 4,
    "syr": 0,
    "ta": 0,
    "te": 0,
    "teo": 0,
    "th": 7,
    "ti": 1,
    "tig": 0,
    "tk": 0,
    "tl": 11,
    "tn": 0,
    "to": 7,
    "tpi": 7,
    "tr": 0,
    "ts": 0,
    "tzm": 38,
    "ug": 0,
    "uk": 34,
    "und": 7,
    "ur": 4,
    "uz": 0,
    "ve": 0,
    "vec": 10,
    "vi": 7,
    "vo": 0,
    "vun": 0,
    "wa": 1,
    "wae": 0,
    "wo": 7,
    "xh": 0,
    "xog": 0,
    "yi": 4,
    "yo": 7,
    "yue": 7,
    "zh": 7,
    "zu": 2,
}
