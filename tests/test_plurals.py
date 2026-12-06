"""Plural categories by CLDR rules, checked against every sample value CLDR lists for every language."""

import importlib.util
import json
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from rational import I18n
from rational.plurals import Operands, operands, ordinal_category, plural_category

ROOT = Path(__file__).resolve().parent.parent
CLDR = ROOT / "scripts" / "cldr" / "plurals.json"
SAMPLE = re.compile(r"(\d+(?:\.\d+)?)(?:c(\d+))?")
CARDINAL = json.loads(CLDR.read_text(encoding="utf-8"))["supplemental"]["plurals-type-cardinal"]
ORDINALS = ROOT / "scripts" / "cldr" / "ordinals.json"
ORDINAL = json.loads(ORDINALS.read_text(encoding="utf-8"))["supplemental"]["plurals-type-ordinal"]


def expand(token: str) -> list[tuple[str, int]]:
    """One sample of the CLDR file ("2~4", "1.5", "1.1c6", "…") as ``(digits, exponent)`` pairs."""
    first, tilde, last = token.partition("~")
    start, end = SAMPLE.fullmatch(first), SAMPLE.fullmatch(last) if tilde else None
    if start is None:
        return []  # the ellipsis that ends a list: "and more like these"
    exponent = int(start.group(2) or 0)
    if end is None:
        return [(start.group(1), exponent)]
    digits = len(start.group(1).partition(".")[2])
    low, high = Decimal(start.group(1)), Decimal(end.group(1))
    step = Decimal(1).scaleb(-digits)
    out, value = [], low
    while value <= high:
        out.append((f"{value:.{digits}f}", exponent))
        value += step
    return out


def samples(rule: str) -> list[tuple[str, str, int]]:
    """``(kind, digits, exponent)`` for every ``@integer`` and ``@decimal`` sample in a CLDR rule."""
    out = []
    for kind, listing in re.findall(r"@(integer|decimal)\s+([^@]*)", rule):
        for token in re.split(r"\s*,\s*", listing.strip()):
            out.extend((kind, digits, exponent) for digits, exponent in expand(token.strip()))
    return out


CASES = [
    (language, name.removeprefix("pluralRule-count-"), rule)
    for language, rules in CARDINAL.items()
    for name, rule in rules.items()
]


def value_of(kind: str, digits: str) -> int | Decimal:
    """What a sample stands for: an integer sample is a whole number, a decimal one shows its decimals."""
    return int(digits) if kind == "integer" else Decimal(digits)


@pytest.mark.parametrize(("language", "category", "rule"), CASES, ids=[f"{lang}-{cat}" for lang, cat, _ in CASES])
def test_every_sample_cldr_lists_is_in_its_category(language, category, rule):
    found = samples(rule)
    assert found, f"{language} {category} has no samples to check"
    wrong = [
        (digits + (f"c{exponent}" if exponent else ""), plural_category(language, value_of(kind, digits), exponent))
        for kind, digits, exponent in found
    ]
    assert [(text, got) for text, got in wrong if got != category] == []


def test_all_the_languages_and_all_the_samples_are_covered():
    assert len(CARDINAL) == 219 and len(CASES) == 219 + sum(len(r) - 1 for r in CARDINAL.values())
    total = sum(len(samples(rule)) for _, _, rule in CASES)
    assert total > 12000  # a parser that quietly skipped them would fail here
    assert {k.removeprefix("pluralRule-count-") for r in CARDINAL.values() for k in r} == {
        "zero",
        "one",
        "two",
        "few",
        "many",
        "other",
    }


ORDINAL_CASES = [
    (language, name.removeprefix("pluralRule-count-"), rule)
    for language, rules in ORDINAL.items()
    for name, rule in rules.items()
]


@pytest.mark.parametrize(
    ("language", "category", "rule"), ORDINAL_CASES, ids=[f"{lang}-{cat}" for lang, cat, _ in ORDINAL_CASES]
)
def test_every_ordinal_sample_cldr_lists_is_in_its_category(language, category, rule):
    found = samples(rule)
    assert found and all(kind == "integer" for kind, _, _ in found)  # ordinals are whole numbers
    wrong = [(digits, ordinal_category(language, int(digits))) for _, digits, _ in found]
    assert [(digits, got) for digits, got in wrong if got != category] == []


def test_all_the_ordinal_languages_are_covered():
    assert len(ORDINAL) == 104 and sum(len(samples(rule)) for _, _, rule in ORDINAL_CASES) > 2000


def test_ordinals_in_the_languages_the_docs_name():
    assert [ordinal_category("en", n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 101, 111)] == [
        "one", "two", "few", "other", "other", "other", "other", "one", "two", "few", "one", "other",
    ]  # fmt: skip
    assert ordinal_category("en-GB", 22) == "two"  # from the language
    assert ordinal_category("fr", 1) == "one" and ordinal_category("fr", 2) == "other"  # 1er, 2e
    assert ordinal_category("pt", 1) == "other"  # 1º, 2º: one form
    assert ordinal_category("xx", 1) == "other"  # no rules: other


def test_translate_picks_the_ordinal_form():
    i18n = I18n(
        {
            "en": {
                "place.one": "{ordinal}st",
                "place.two": "{ordinal}nd",
                "place.few": "{ordinal}rd",
                "place.other": "{ordinal}th",
            },
            "fr": {"place.one": "{ordinal}er", "place.other": "{ordinal}e"},
        }
    )
    assert [i18n.translate("en", "place", ordinal=n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 112)] == [
        "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "112th",
    ]  # fmt: skip
    assert i18n.translate("fr", "place", ordinal=1) == "1er" and i18n.translate("fr", "place", ordinal=2) == "2e"
    assert I18n({"en": {"place": "#{ordinal}"}}).translate("en", "place", ordinal=3) == "#3"  # no forms
    assert i18n.translate("en", "place", ordinal=True) == "place"  # a bool is not a number of places


def test_the_ordinal_rules_follow_babel():
    pytest.importorskip("babel")
    from babel import Locale

    for language in ("en", "fr", "it", "sv", "ca", "cy", "hu", "ka", "kk", "mr", "ne", "sq", "bn", "gu", "as"):
        locale = Locale.parse(language)
        for number in [*range(300), 1000, 10000, 1000000]:
            assert ordinal_category(language, number) == locale.ordinal_form(number), (language, number)


def test_the_generated_module_is_what_the_script_writes():
    spec = importlib.util.spec_from_file_location(
        "generate_plural_rules", ROOT / "scripts" / "generate_plural_rules.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["generate_plural_rules"] = module
    spec.loader.exec_module(module)
    source = module.generate(CLDR)
    try:
        formatted = subprocess.run(
            [sys.executable, "-m", "ruff", "format", "--stdin-filename", "_plural_rules.py", "-"],
            input=source,
            capture_output=True,
            text=True,
            check=True,
            encoding="utf-8",
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("ruff is not installed")
    assert formatted == (ROOT / "src" / "rational" / "_plural_rules.py").read_text(encoding="utf-8").replace(
        "\r\n", "\n"
    )


def test_the_unicode_notice_travels_with_the_rules():
    source = (ROOT / "src" / "rational" / "_plural_rules.py").read_text(encoding="utf-8")
    assert "UNICODE LICENSE V3" in source and "Copyright © 1991-2025 Unicode, Inc." in source
    assert (ROOT / "scripts" / "cldr" / "LICENSE-UNICODE.txt").read_text(encoding="utf-8").strip() in source


# -- operands -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        (0, Operands(0, 0, 0, 0, 0, 0, 0)),
        (-7, Operands(7, 7, 0, 0, 0, 0, 0)),
        (1.5, Operands(Decimal("1.5"), 1, 1, 1, 5, 5, 0)),
        (2.0, Operands(Decimal("2.0"), 2, 1, 0, 0, 0, 0)),  # a float prints "2.0": one visible decimal
        (-0.25, Operands(Decimal("0.25"), 0, 2, 2, 25, 25, 0)),
        (Decimal("1.50"), Operands(Decimal("1.50"), 1, 2, 1, 50, 5, 0)),
        (Decimal("1.05"), Operands(Decimal("1.05"), 1, 2, 2, 5, 5, 0)),
        (Decimal("0.100"), Operands(Decimal("0.100"), 0, 3, 1, 100, 1, 0)),
        (Decimal("1E+2"), Operands(100, 100, 0, 0, 0, 0, 0)),
        (
            Decimal("123456789.123456789"),
            Operands(Decimal("123456789.123456789"), 123456789, 9, 9, 123456789, 123456789, 0),
        ),
        (1e-05, Operands(Decimal("0.00001"), 0, 5, 5, 1, 1, 0)),
        (1e22, Operands(10**22, 10**22, 0, 0, 0, 0, 0)),
        (True, Operands(1, 1, 0, 0, 0, 0, 0)),
    ],
)
def test_operands_count_the_decimals_a_number_shows(number, expected):
    assert operands(number) == expected


def test_operands_of_a_compact_number_and_of_what_is_not_a_number():
    assert operands(1.2, 6) == Operands(Decimal(1200000), 1200000, 0, 0, 0, 0, 6)
    assert operands(1, 3) == Operands(1000, 1000, 0, 0, 0, 0, 3)
    assert operands(1.2, -1) == Operands(Decimal("0.12"), 0, 2, 2, 12, 12, -1)
    for odd in (float("nan"), float("inf"), -float("inf"), Decimal("NaN"), Decimal("Infinity")):
        assert operands(odd) is None
        assert plural_category("en", odd) == "other"


def test_floats_and_decimals_in_the_languages_the_docs_name():
    assert plural_category("en", 1) == "one" and plural_category("en", 1.0) == "other"
    assert plural_category("en", Decimal(1)) == "one" and plural_category("en", Decimal("1.0")) == "other"
    assert plural_category("fr", 1.5) == "one" and plural_category("fr", 2.0) == "other"
    assert plural_category("ru", 2.5) == "other" and plural_category("ru", 22) == "few"
    assert plural_category("ru", Decimal("22.0")) == "other"  # "22.0 товара" is the fractional form
    assert plural_category("fr", 1000000) == "many" and plural_category("fr", 1.2, 6) == "many"
    assert plural_category("fr", 1.2, 3) == "other" and plural_category("es", 5, 6) == "many"
    assert plural_category("en", -1) == "one" and plural_category("ar", -3) == "few"


def test_the_sign_is_ignored_and_big_numbers_work():
    for language in ("en", "ru", "ar", "pl", "cy", "ga"):
        for number in (0, 1, 2, 3, 5, 11, 21, 101, 1234567890123456789012):
            assert plural_category(language, -number) == plural_category(language, number)


# -- language tags --------------------------------------------------------------------------------------


def test_tags_fall_back_from_region_to_language_and_unknown_languages_have_only_other():
    assert plural_category("pt", 0) == "one" and plural_category("pt-BR", 0) == "one"
    assert plural_category("pt-PT", 0) == "other" and plural_category("pt_pt", 0) == "other"  # CLDR lists pt-PT itself
    assert plural_category("pt-PT", 1) == "one"
    assert plural_category("zh-Hant-TW", 1) == "other" and plural_category("sr-Latn-RS", 2) == "few"
    assert plural_category("xx", 1) == "other" and plural_category("", 1) == "other"
    assert plural_category("RU", 3) == "few"


# -- the catalog ---------------------------------------------------------------------------------------------


CATALOGS = {
    "en": {"items.one": "{count} item", "items.other": "{count} items"},
    "ru": {
        "items.one": "{count} товар",
        "items.few": "{count} товара",
        "items.many": "{count} товаров",
        "items.other": "{count} товара (дробное)",
    },
    "ar": {
        "items.zero": "لا عناصر",
        "items.one": "عنصر",
        "items.two": "عنصران",
        "items.few": "{count} عناصر",
        "items.many": "{count} عنصرًا",
        "items.other": "{count} عنصر",
    },
    "fr": {"items.one": "{count} article", "items.many": "{count} d'articles", "items.other": "{count} articles"},
    "ja": {"items.other": "{count}個"},
    "pl": {"items.one": "1", "items.few": "few", "items.many": "many", "items.other": "other"},
}


@pytest.mark.parametrize(
    ("locale", "count", "expected"),
    [
        ("en", 1, "1 item"),
        ("en", 0, "0 items"),
        ("en", 1.5, "1.5 items"),
        ("ru", 1, "1 товар"),
        ("ru", 21, "21 товар"),
        ("ru", 3, "3 товара"),
        ("ru", 11, "11 товаров"),
        ("ru", 0, "0 товаров"),
        ("ru", 1.5, "1.5 товара (дробное)"),
        ("ar", 0, "لا عناصر"),
        ("ar", 2, "عنصران"),
        ("ar", 7, "7 عناصر"),
        ("ar", 25, "25 عنصرًا"),
        ("ar", 100, "100 عنصر"),
        ("fr", 0, "0 article"),
        ("fr", 1, "1 article"),
        ("fr", 2, "2 articles"),
        ("fr", 1000000, "1000000 d'articles"),
        ("ja", 1, "1個"),
        ("ja", 100, "100個"),
        ("pt-BR", 5, "5 items"),  # no pt catalog: the default's, by the default's language (English)
    ],
)
def test_translate_picks_the_form_of_the_catalogs_language(locale, count, expected):
    assert I18n(CATALOGS).translate(locale, "items", count=count) == expected


def test_exact_counts_win_over_the_categories_so_existing_catalogs_behave_as_before():
    i18n = I18n(
        {
            "en": {
                "items.zero": "no items",
                "items.one": "one item",
                "items.two": "a pair",
                "items.other": "{count} items",
            },
            "fr": {"items.zero": "aucun article", "items.one": "{count} article", "items.other": "{count} articles"},
            "pl": CATALOGS["pl"] | {"items.zero": "none", "items.two": "two"},
        }
    )
    assert [i18n.translate("en", "items", count=n) for n in (0, 1, 2, 3)] == [
        "no items",
        "one item",
        "a pair",
        "3 items",
    ]
    assert i18n.translate("fr", "items", count=0) == "aucun article"  # not French's "one": the exact 0 wins
    assert i18n.translate("fr", "items", count=1) == "1 article"
    assert i18n.translate("pl", "items", count=0) == "none" and i18n.translate("pl", "items", count=2) == "two"
    assert i18n.translate("pl", "items", count=3) == "few" and i18n.translate("pl", "items", count=5) == "many"


def test_a_missing_form_falls_to_other_and_then_to_the_plain_key():
    i18n = I18n({"ru": {"items.other": "много", "plain": "простой"}, "en": {"items": "{count} thing(s)"}})
    assert i18n.translate("ru", "items", count=3) == "много"  # no .few: other
    assert i18n.translate("ru", "plain", count=3) == "простой"
    assert i18n.translate("en", "items", count=3) == "3 thing(s)"
    assert i18n.translate("en", "missing", count=3) == "missing"


def test_decimals_count_as_numbers_and_other_values_do_not():
    i18n = I18n(
        {**CATALOGS, "en": {"items.one": "{count} item", "items.two": "a pair", "items.other": "{count} items"}}
    )
    assert i18n.translate("en", "items", count=Decimal(1)) == "1 item"
    assert i18n.translate("en", "items", count=Decimal("1.00")) == "1.00 items"  # shows decimals: not the exact 1
    assert i18n.translate("en", "items", count=2) == "a pair"
    assert (
        i18n.translate("en", "items", count=2.0) == "2.0 items"
        and i18n.translate("en", "items", count=1.0) == "1.0 items"
    )
    assert i18n.translate("en", "items", count=Decimal("2E+0")) == "a pair"
    assert i18n.translate("ru", "items", count=Decimal("2.5")) == "2.5 товара (дробное)"
    assert i18n.translate("en", "items", count=float("nan")) == "nan items"
    assert (
        I18n({"en": {"items.one": "one", "items": "any"}}).translate("en", "items", count="1") == "any"
    )  # text: no plural


def test_the_rules_follow_babel_for_integers_and_decimals():
    pytest.importorskip("babel")
    from babel import Locale

    for language in ("en", "ru", "pl", "ar", "fr", "pt", "ja", "he", "cy", "lv", "ga", "sl", "hi", "lt", "cs"):
        locale = Locale.parse(language)
        for number in [*range(300), 1000000, Decimal("1.0"), Decimal("0.5"), Decimal("2.50"), Decimal("11.1")]:
            assert plural_category(language, number) == locale.plural_form(number), (language, number)
