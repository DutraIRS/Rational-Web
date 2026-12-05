"""Generate ``src/rational/_plural_rules.py`` from the Unicode CLDR plural rules.

    python scripts/generate_plural_rules.py [path/to/plurals.json]

The default input is ``scripts/cldr/plurals.json``: ``cldr-core/supplemental/plurals.json`` of a
CLDR release (https://github.com/unicode-org/cldr-json). To move to a newer CLDR, replace that file,
run this script and run ``tests/test_plurals.py``, which checks the generated rules against the
sample values the file lists for every category of every language.

Each distinct set of rules becomes one Python function, so nothing is parsed at run time. If ``ruff`` is
installed, the output is formatted with it.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = ROOT / "scripts" / "cldr" / "plurals.json"
OUTPUT = ROOT / "src" / "rational" / "_plural_rules.py"
LICENSE = ROOT / "scripts" / "cldr" / "LICENSE-UNICODE.txt"
CATEGORIES = ("zero", "one", "two", "few", "many")  # "other" is what is left
OPERANDS = "nivwftce"

TOKEN = re.compile(r"\s*(and|or|!=|=|%|\.\.|,|[nivwftce]|\d+)")


class Parser:
    """The condition language of UTS #35: ``i = 1 and v = 0 or n % 10 = 2..4``."""

    def __init__(self, text: str) -> None:
        self.tokens: list[str] = []
        position = 0
        text = text.strip()
        while position < len(text):
            match = TOKEN.match(text, position)
            if match is None:
                raise ValueError(f"cannot read {text[position:]!r} in {text!r}")
            self.tokens.append(match.group(1))
            position = match.end()
        self.at = 0

    def peek(self) -> str | None:
        return self.tokens[self.at] if self.at < len(self.tokens) else None

    def take(self) -> str:
        token = self.tokens[self.at]
        self.at += 1
        return token

    def parse(self) -> list[list[str]]:
        """``or`` of ``and`` of relations, as Python expressions."""
        branches = [self.and_condition()]
        while self.peek() == "or":
            self.take()
            branches.append(self.and_condition())
        if self.peek() is not None:
            raise ValueError(f"unexpected {self.peek()!r}")
        return branches

    def and_condition(self) -> list[str]:
        relations = [self.relation()]
        while self.peek() == "and":
            self.take()
            relations.append(self.relation())
        return relations

    def relation(self) -> str:
        operand = self.take()
        if operand not in OPERANDS:
            raise ValueError(f"{operand!r} is not an operand")
        operand = "e" if operand == "c" else operand
        subject = operand
        if self.peek() == "%":
            self.take()
            subject = f"{operand} % {self.take()}"
        negated = self.take() == "!="
        values: list[str] = []
        ranges: list[str] = []
        while True:
            low = self.take()
            if self.peek() == "..":
                self.take()
                ranges.append(f"_between({subject}, {low}, {self.take()})")
            else:
                values.append(low)
            if self.peek() != ",":
                break
            self.take()
        if not ranges:
            return members(subject, values, negated)
        parts = ([members(subject, values, False)] if values else []) + ranges
        if len(parts) == 1:
            return f"not {parts[0]}" if negated else parts[0]
        joined = " or ".join(parts)
        return f"not ({joined})" if negated else f"({joined})"


def members(subject: str, values: list[str], negated: bool) -> str:
    if len(values) == 1:
        return f"{subject} {'!=' if negated else '=='} {values[0]}"
    return f"{subject} {'not in' if negated else 'in'} ({', '.join(values)})"


def expression(branches: list[list[str]]) -> str:
    groups = [" and ".join(relations) for relations in branches]
    if len(groups) > 1:  # parenthesised, so that the precedence of and over or is plain to read
        groups = [f"({group})" if " and " in group else group for group in groups]
    return " or ".join(groups)


def function(index: int, rules: dict[str, str]) -> str:
    lines = [f"def _rules_{index}(n: Number, i: int, v: int, w: int, f: int, t: int, e: int) -> str:"]
    comments = [
        line
        for category in CATEGORIES
        if category in rules
        for line in textwrap.wrap(
            f"{category}: {rules[category]}", width=100, initial_indent="    # ", subsequent_indent="    #     "
        )
    ]
    body = [
        f'    if {expression(Parser(rules[category]).parse())}:\n        return "{category}"'
        for category in CATEGORIES
        if category in rules
    ]
    return "\n".join([*lines, *comments, *body, '    return "other"', ""])


def load(path: Path) -> tuple[dict[str, dict[str, str]], str]:
    data = json.loads(path.read_text(encoding="utf-8"))["supplemental"]
    version = f"CLDR {data['version']['_cldrVersion']}"
    languages: dict[str, dict[str, str]] = {}
    for tag, rules in data["plurals-type-cardinal"].items():
        languages[tag.lower()] = {
            key.removeprefix("pluralRule-count-"): value.partition("@")[0].strip()
            for key, value in rules.items()
            if key != "pluralRule-count-other"
        }
    return languages, version


def generate(path: Path) -> str:
    languages, version = load(path)
    distinct: dict[str, int] = {}
    functions: list[str] = []
    index_of: dict[str, int] = {}
    for tag in sorted(languages):
        rules = languages[tag]
        key = json.dumps(rules, sort_keys=True)
        if key not in distinct:
            distinct[key] = len(functions)
            functions.append(function(len(functions), rules))
        index_of[tag] = distinct[key]
    table = "\n".join(f'    "{tag}": {index_of[tag]},' for tag in sorted(index_of))
    names = ", ".join(f"_rules_{i}" for i in range(len(functions)))
    notice = LICENSE.read_text(encoding="utf-8").strip()
    return (
        f'''"""Plural rules of every language in Unicode {version}: generated, do not edit.

Run ``python scripts/generate_plural_rules.py`` to regenerate this module from the CLDR data in
``scripts/cldr/plurals.json``. The rules are those of ``supplemental/plurals.json`` (cardinal numbers),
written as Python. ``LANGUAGES`` maps a lowercase language tag to the index of its function in ``RULES``;
a function takes the plural operands of UTS #35 (``n i v w f t e``) and returns the category.

The Unicode data this module is derived from comes with this notice:

{notice}
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

Number = int | Decimal


def _between(x: Number, low: int, high: int) -> bool:
    """``x = low..high`` in the rule language: a whole number within the range."""
    return low <= x <= high and x == int(x)


'''
        + "\n\n".join(functions)
        + f"""

RULES: tuple[Callable[[Number, int, int, int, int, int, int], str], ...] = ({names},)

LANGUAGES: dict[str, int] = {{
{table}
}}
"""
    )


def main(argv: list[str]) -> None:
    source = Path(argv[1]) if len(argv) > 1 else DEFAULT_INPUT
    OUTPUT.write_text(generate(source), encoding="utf-8", newline="\n")
    try:
        subprocess.run([sys.executable, "-m", "ruff", "format", str(OUTPUT)], check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        print("ruff is not installed: the output is not formatted", file=sys.stderr)
    print(f"wrote {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv)
