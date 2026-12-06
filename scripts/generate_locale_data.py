"""Generate ``src/rational/_locale_data.py``: how each language writes numbers and dates, from Unicode CLDR.

    python scripts/generate_locale_data.py <cldr-json folder>

The folder holds the unpacked npm packages of one CLDR release (https://github.com/unicode-org/cldr-json),
as ``npm pack`` and ``tar`` leave them::

    npm pack cldr-core@47.0.0 cldr-numbers-full@47.0.0 cldr-dates-full@47.0.0
    for f in *.tgz; do mkdir "${f%.tgz}" && tar -xzf "$f" -C "${f%.tgz}"; done

Only the locales CLDR rates "modern" are kept. For each: the number symbols and patterns of its default
numbering system (and that system's digits, when they are not 0 to 9), and the Gregorian month and day names,
AM and PM, era names and the date, time and date-time patterns. A locale stores only what differs from its
parent locale (``pt-PT`` from ``pt``), so the module stays small; ``rational.formatting`` puts them together.
Then run ``tests/test_formatting.py``, which compares the output with Babel when it is installed.
"""

from __future__ import annotations

import json
import pprint
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "src" / "rational" / "_locale_data.py"
LICENSE = ROOT / "scripts" / "cldr" / "LICENSE-UNICODE.txt"
STYLES = ("full", "long", "medium", "short")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")  # in the order of date.weekday()


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def package(folder: Path, name: str) -> Path:
    found = sorted(folder.glob(f"{name}-*/package"))
    if not found:
        raise SystemExit(f"{folder} has no unpacked {name} package")
    return found[-1]


def numbers(main: Path, tag: str, digits_of: dict[str, str]) -> dict[str, Any]:
    data = read(main / tag / "numbers.json")["main"][tag]["numbers"]
    system = data["defaultNumberingSystem"]
    if system not in digits_of:  # an algorithmic system (roman, hanidec in some calendars): write 0 to 9
        system = "latn"
    symbols = data[f"symbols-numberSystem-{system}"]
    record = {
        "decimal": symbols["decimal"],
        "group": symbols["group"],
        "minus": symbols["minusSign"],
        "plus": symbols["plusSign"],
        "percent": symbols["percentSign"],
        "decimal_pattern": data[f"decimalFormats-numberSystem-{system}"]["standard"],
        "percent_pattern": data[f"percentFormats-numberSystem-{system}"]["standard"],
        "min_grouping": int(data["minimumGroupingDigits"]),
    }
    if system != "latn":
        record["digits"] = digits_of[system]
    return record


def names(group: dict[str, Any], keys: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(group[k] for k in keys)


def minutes(text: str) -> int:
    hours, _, mins = text.partition(":")
    return int(hours) * 60 + int(mins)


def day_periods(rules: dict[str, dict[str, str]], names: dict[str, str]) -> dict[str, Any]:
    """The flexible day periods of field ``B`` ("in the morning", 午夜): exact times, then spans of minutes."""
    at = tuple(sorted((minutes(r["_at"]), names[k]) for k, r in rules.items() if "_at" in r))
    spans = tuple(
        sorted((minutes(r["_from"]), minutes(r["_before"]), names[k]) for k, r in rules.items() if "_from" in r)
    )
    return {"periods_at": at, "periods": spans}


def dates(main: Path, tag: str, period_rules: dict[str, Any]) -> dict[str, Any]:
    calendar = read(main / tag / "ca-gregorian.json")["main"][tag]["dates"]["calendars"]["gregorian"]
    months = tuple(str(m) for m in range(1, 13))
    record: dict[str, Any] = {
        "months": names(calendar["months"]["format"]["wide"], months),
        "months_abbr": names(calendar["months"]["format"]["abbreviated"], months),
        "months_alone": names(calendar["months"]["stand-alone"]["wide"], months),
        "months_alone_abbr": names(calendar["months"]["stand-alone"]["abbreviated"], months),
        "days": names(calendar["days"]["format"]["wide"], DAYS),
        "days_abbr": names(calendar["days"]["format"]["abbreviated"], DAYS),
        "days_alone": names(calendar["days"]["stand-alone"]["wide"], DAYS),
        "days_alone_abbr": names(calendar["days"]["stand-alone"]["abbreviated"], DAYS),
        "am": calendar["dayPeriods"]["format"]["abbreviated"]["am"],
        "pm": calendar["dayPeriods"]["format"]["abbreviated"]["pm"],
        "eras": (calendar["eras"]["eraAbbr"]["0"], calendar["eras"]["eraAbbr"]["1"]),
        "date": names(calendar["dateFormats"], STYLES),
        "time": names(calendar["timeFormats"], STYLES),
        "datetime": names(calendar["dateTimeFormats"], STYLES),
    }
    for alone, own in (("months_alone", "months"), ("months_alone_abbr", "months_abbr")):
        if record[alone] == record[own]:
            del record[alone]  # the usual case: the formatting module falls back to the format names
    for alone, own in (("days_alone", "days"), ("days_alone_abbr", "days_abbr")):
        if record[alone] == record[own]:
            del record[alone]
    if any("B" in pattern for pattern in record["time"]):
        rules = period_rules.get(tag) or period_rules[tag.partition("-")[0]]
        record.update(day_periods(rules, calendar["dayPeriods"]["format"]["abbreviated"]))
    return record


def parent_of(tag: str, explicit: dict[str, str]) -> str | None:
    if tag in explicit:
        parent = explicit[tag]
        return None if parent == "root" else parent
    return tag.rpartition("-")[0] or None


def generate(folder: Path) -> str:
    core = package(folder, "cldr-core")
    numbers_main = package(folder, "cldr-numbers-full") / "main"
    dates_main = package(folder, "cldr-dates-full") / "main"
    version = read(core / "package.json")["version"].partition(".")[0]
    levels = read(core / "coverageLevels.json")["effectiveCoverageLevels"]
    tags = sorted(tag for tag, level in levels.items() if level == "modern" and tag != "und")  # und: the root
    explicit = read(core / "supplemental" / "parentLocales.json")["supplemental"]["parentLocales"]["parentLocale"]
    systems = read(core / "supplemental" / "numberingSystems.json")["supplemental"]["numberingSystems"]
    digits_of = {name: s["_digits"] for name, s in systems.items() if s["_type"] == "numeric"}
    period_rules = read(core / "supplemental" / "dayPeriods.json")["supplemental"]["dayPeriodRuleSet"]

    full = {tag: {**numbers(numbers_main, tag, digits_of), **dates(dates_main, tag, period_rules)} for tag in tags}
    parents: dict[str, str] = {}
    stored: dict[str, dict[str, Any]] = {}
    for tag in tags:
        parent = parent_of(tag, explicit)
        while parent is not None and parent not in full:
            parent = parent_of(parent, explicit)
        own = full[tag]
        if parent is None:
            stored[tag.lower()] = own
            continue
        parents[tag.lower()] = parent.lower()
        # What the parent does not say the same way; a key the child lacks (a stand-alone name equal to the
        # format name) but the parent has must be stated, or the child would inherit the parent's.
        diff = {k: v for k, v in own.items() if full[parent].get(k) != v}
        diff.update({k: None for k in full[parent] if k not in own})
        stored[tag.lower()] = diff
    notice = LICENSE.read_text(encoding="utf-8").strip()
    body = pprint.pformat(stored, width=110, sort_dicts=True)
    parent_table = pprint.pformat(parents, width=110, sort_dicts=True)
    return f'''"""How each language writes numbers and dates, from Unicode CLDR {version}: generated, do not edit.

Run ``python scripts/generate_locale_data.py`` to regenerate it (its docstring says from what). ``LOCALES``
maps a lowercase locale tag to what it says differently from its parent in ``PARENTS`` (a tag missing there
has none and says everything); :mod:`rational.formatting` puts the two together. A stand-alone name set to
``None`` is the same as the format name.

The Unicode data this module is derived from comes with this notice:

{notice}
"""

from typing import Any

PARENTS: dict[str, str] = {parent_table}

LOCALES: dict[str, dict[str, Any]] = {body}
'''


def main(argv: list[str]) -> None:
    if len(argv) != 2:
        raise SystemExit(__doc__)
    OUTPUT.write_text(generate(Path(argv[1])), encoding="utf-8", newline="\n")
    try:
        subprocess.run([sys.executable, "-m", "ruff", "format", str(OUTPUT)], check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        print("ruff is not installed: the output is not formatted", file=sys.stderr)
    print(f"wrote {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv)
