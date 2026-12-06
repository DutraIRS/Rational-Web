"""Numbers and dates written each language's way, from the CLDR data in rational._locale_data."""

import importlib.util
import os
import re
import subprocess
import sys
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path

import pytest

from rational import App, I18n, Page, Text, _locale_data
from rational._locale_data import LOCALES
from rational.formatting import (
    format_date,
    format_datetime,
    format_number,
    format_percent,
    format_time,
    locale_data,
)
from rational.testing import TestClient

NBSP, NNBSP, LRM = "\xa0", " ", "‎"
DAY = date(2026, 3, 5)
ROOT = Path(__file__).resolve().parent.parent


def test_numbers_in_the_languages_the_docs_name():
    assert format_number(1234567.891, "de") == "1.234.567,891"
    assert format_number(1234.5, "en", decimals=2) == "1,234.50"
    assert format_number(1234567, "hi") == "12,34,567"  # groups of two after the first three
    assert format_number(1234.5, "fa") == "۱٬۲۳۴٫۵"  # Persian digits and signs
    assert format_number(-1234.5, "ar") == LRM + "-1,234.5"  # CLDR's minus for Arabic keeps text direction
    assert format_number(1234, "fr") == "1" + NNBSP + "234"


def test_some_languages_group_only_from_five_digits():
    # CLDR's minimumGroupingDigits is 2 in Spanish and Bulgarian: "1234", but "12.345"; Chromium agrees.
    assert format_number(1234, "es") == "1234" and format_number(12345, "es") == "12.345"
    assert format_number(1234, "bg") == "1234"


def test_rounding_and_decimals():
    assert format_number(2.5, "en", decimals=0) == "2" and format_number(3.5, "en", decimals=0) == "4"  # to even
    assert format_number(0.1 + 0.2, "en") == "0.3"  # the digits the float prints with, rounded to three
    assert format_number(Decimal("1.23456"), "en") == "1.235"
    assert format_number(1.5, "en", decimals=3) == "1.500"
    assert format_number(-0.0001, "en") == "0"  # rounds to zero: no minus
    assert format_number(7, "en") == "7" and format_number(-7, "en") == "-7"
    assert format_number(float("nan"), "en") == "NaN" and format_number(float("-inf"), "en") == "-∞"


def test_percentages():
    assert format_percent(0.256, "en") == "26%"
    assert format_percent(0.256, "fr") == "26" + NBSP + "%"
    assert format_percent(0.05, "tr") == "%5"  # the sign before the number
    assert format_percent(0.1234, "en", decimals=1) == "12.3%"
    assert format_percent(-0.05, "de") == "-5" + NBSP + "%"


def test_dates_and_times():
    assert format_date(DAY, "en", "full") == "Thursday, March 5, 2026"
    assert format_date(DAY, "en") == "Mar 5, 2026"
    assert format_date(DAY, "pt", "long") == "5 de março de 2026"
    assert format_date(DAY, "ru", "long") == "5 марта 2026" + NNBSP + "г."  # the month in the genitive
    assert format_date(DAY, "ja", "short") == "2026/03/05"
    assert format_time(time(14, 5), "en", "short") == "2:05" + NNBSP + "PM"
    assert format_time(time(14, 5), "de", "short") == "14:05"
    assert format_datetime(datetime(2026, 3, 5, 14, 5), "ja") == "2026/03/05 14:05:00"
    assert format_datetime(datetime(2026, 3, 5, 14, 5), "en", "short") == "3/5/26, 2:05" + NNBSP + "PM"


def test_flexible_day_periods():
    shown = [format_time(time(h, m), "zh-Hant", "short") for h, m in ((0, 0), (3, 0), (9, 5), (12, 0), (20, 0))]
    assert shown == ["午夜12:00", "凌晨3:00", "上午9:05", "中午12:00", "晚上8:00"]


def test_the_time_zone_is_the_tzinfos_name_or_left_out():
    aware = datetime(2026, 3, 5, 14, 5, tzinfo=UTC)
    assert format_time(aware, "en", "long") == "2:05:00" + NNBSP + "PM UTC"
    assert format_time(time(14, 5), "en", "full") == "2:05:00" + NNBSP + "PM"  # naive: no zone, no space
    assert format_time(time(9, 5), "zh-Hant", "full") == "上午9:05:00"  # its zone in brackets goes too


def test_unknown_tags_fall_back_to_their_language_then_to_english():
    assert format_number(1234.5, "de-XX") == format_number(1234.5, "de")
    assert format_number(1234.5, "pt_BR") == "1.234,5"
    assert format_date(DAY, "xx") == format_date(DAY, "en")
    assert locale_data("PT-pt")["min_grouping"] == 2  # tags are not case-sensitive


def test_regional_variants_inherit_and_override():
    assert format_date(DAY, "pt-PT", "short") == "05/03/26" and format_date(DAY, "pt", "short") == "05/03/2026"
    assert format_number(1234, "de-CH") == "1’234"
    assert format_number(1234, "de-AT") == "1" + NBSP + "234"  # Chromium agrees; Babel says 1.234


def test_a_style_must_be_one_of_the_four():
    with pytest.raises(ValueError, match="style must be one of"):
        format_date(DAY, "en", "tiny")  # type: ignore[arg-type]


@pytest.mark.parametrize("tag", sorted(LOCALES))
def test_every_locale_writes_every_format(tag):
    moment = datetime(2026, 12, 31, 23, 59, 58)
    for style in ("full", "long", "medium", "short"):
        assert format_date(moment.date(), tag, style) and format_datetime(moment, tag, style)
        assert format_time(moment.time(), tag, style)
    assert format_number(-1234567.891, tag) and format_percent(0.5, tag)


# Babel is built from CLDR by another route; it is compared only when built from the same release. Where the
# two differ, Chromium's Intl (ICU) sides with this module: a regional default of native digits (ar-BH), CLDR's
# bidi marks in signs, the minimum grouping digits (bg), the minus sign U+2212 (sv), af-NA's and en-JM's
# patterns. Those are left out.
BABEL_LOCALES = [
    "en", "en-GB", "de", "fr", "es", "es-MX", "pt", "pt-PT", "it", "nl", "ru", "uk", "pl", "cs", "sv", "da",
    "fi", "nb", "el", "tr", "he", "ar", "fa", "hi", "bn", "ja", "zh", "zh-Hant", "ko", "th", "vi", "id", "ro",
]  # fmt: skip


OUR_CLDR = re.search(r"Unicode CLDR (\d+)", _locale_data.__doc__ or "").group(1)


def babel_locale(tag):
    babel = pytest.importorskip("babel")
    from babel.core import get_cldr_version

    if get_cldr_version() != OUR_CLDR:  # each CLDR release rewords some names: compare like with like
        pytest.skip(f"Babel {babel.__version__} has CLDR {get_cldr_version()}, this module CLDR {OUR_CLDR}")
    return babel.Locale.parse(tag, sep="-")


def same_number(tag, ours, theirs):
    """Equal once CLDR's bidi marks, its minus sign and the locale's own digits are put aside (Babel drops them)."""
    data = locale_data(tag)
    table = {ord(c): None for c in "‎‏؜"} | {0x2212: "-"}
    if "digits" in data:  # with the locale's own digits come its own signs; Babel writes 0 to 9 and %
        table |= str.maketrans(data["digits"], "0123456789") | {
            ord(c): "%" for c in data["percent"] if ord(c) not in table
        }
    return ours.translate(table) == theirs.translate(table)


@pytest.mark.parametrize("tag", BABEL_LOCALES)
def test_numbers_match_babel(tag):
    locale = babel_locale(tag)
    from babel import numbers

    small_too = locale_data(tag)["min_grouping"] == 1  # Babel ignores minimum grouping digits
    for value in (0, 7, -1, 12345, 123456.789, -98765.4321, Decimal("0.0005"), 1000000, 2.5):
        if small_too or abs(value) >= 10000:
            theirs = numbers.format_decimal(value, locale=locale, numbering_system="default")
            assert same_number(tag, format_number(value, tag), theirs), value
    for value in (0, 0.256, 1, -0.05, 123.456):
        if small_too or abs(value) >= 100:
            theirs = numbers.format_percent(value, locale=locale, numbering_system="default")
            assert same_number(tag, format_percent(value, tag), theirs), value


@pytest.mark.parametrize("tag", BABEL_LOCALES)
def test_dates_and_times_match_babel(tag):
    locale = babel_locale(tag)
    from babel import dates

    for day in (date(2026, 1, 1), DAY, date(1999, 12, 31)):
        for style in ("full", "long", "medium", "short"):
            assert format_date(day, tag, style) == dates.format_date(day, style, locale=locale), (day, style)
    for moment in (time(0, 0), time(9, 5, 7), time(12, 30), time(23, 59, 59)):
        for style in ("medium", "short"):
            assert format_time(moment, tag, style) == dates.format_time(moment, style, locale=locale), moment
    moment = datetime(2026, 3, 5, 9, 5, 7)
    for style in ("medium", "short"):
        assert format_datetime(moment, tag, style) == dates.format_datetime(moment, style, tzinfo=None, locale=locale)


def test_the_generated_module_is_what_the_script_writes():
    """Set CLDR_JSON to a folder of the unpacked CLDR packages (see the script) to run it."""
    folder = os.environ.get("CLDR_JSON")
    if not folder:
        pytest.skip("CLDR_JSON is not set")
    spec = importlib.util.spec_from_file_location("generate_locale_data", ROOT / "scripts" / "generate_locale_data.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = module.generate(Path(folder))
    formatted = subprocess.run(
        [sys.executable, "-m", "ruff", "format", "--stdin-filename", "_locale_data.py", "-"],
        input=source,
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
    ).stdout
    assert formatted == (ROOT / "src" / "rational" / "_locale_data.py").read_text(encoding="utf-8")


# ---- in catalog messages and on the context ---------------------------------------------------------------


def test_catalog_messages_format_numbers_and_dates_on_request():
    i18n = I18n(
        {
            "en": {"total": "{n:number} people", "share": "{p:percent}", "on": "on {d:long}", "raw": "{n} / {n:.1f}"},
            "de": {"total": "{n:number} Personen", "on": "am {d:long}"},
        }
    )
    assert i18n.translate("en", "total", n=1234567) == "1,234,567 people"
    assert i18n.translate("de", "total", n=1234567) == "1.234.567 Personen"
    assert i18n.translate("en", "share", p=0.25) == "25%"
    assert i18n.translate("de", "on", d=DAY) == "am 5. März 2026"
    assert i18n.translate("en", "raw", n=1234.5) == "1234.5 / 1234.5"  # without a spec, as before
    assert I18n({"en": {"y": "{d.year}: {d:%Y-%m-%d}"}}).translate("en", "y", d=DAY) == "2026: 2026-03-05"
    assert i18n.translate("en", "total", n=True) == "{n:number} people"  # a bool is not a number: as before


def test_the_context_formats_in_the_visitors_language():
    app = App(i18n=I18n({"en": {}, "de": {}}))

    @app.page("/")
    class Home(Page):
        def render(self):
            ctx = self.context
            return Text(f"{ctx.format_number(1234.5)} | {ctx.format_percent(0.5)} | {ctx.format_date(DAY, 'long')}")

    client = TestClient(app)
    client.http.cookies.set("rw_lang", "de")
    html = client.http.get("/").text  # the HTML itself: the test DOM's text turns a no-break space into a space
    assert "1.234,5 | 50" + NBSP + "% | 5. März 2026" in html
