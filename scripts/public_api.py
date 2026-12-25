"""The public API of the package as text, one line for each name, with the arguments it takes.

    python scripts/public_api.py           # print it
    python scripts/public_api.py --write   # after a change on purpose: update tests/public_api.txt

Public is what docs/stability.rst says: the names that ``rational`` exports and the ones in the API reference
(docs/api.rst). Types are left out, so that a wider or more exact annotation is no change.
"""

from __future__ import annotations

import importlib
import inspect
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import rational

ROOT = Path(__file__).resolve().parent.parent
REFERENCE = ROOT / "docs" / "api.rst"
RECORD = ROOT / "tests" / "public_api.txt"
_DIRECTIVE = re.compile(r"^\.\. auto(\w+):: (\S+)\n((?:[ ]{3}.*\n?)*)", re.MULTILINE)
_MEMBERS = re.compile(r":members:((?:.*)(?:\n {6,}.*)*)")
_EXCLUDED = re.compile(r":exclude-members:((?:.*)(?:\n {6,}.*)*)")
_ADDRESS = re.compile(r"<[^<>]* at 0x[0-9A-Fa-f]+>")


def arguments(target: Any, *, bound: bool = False) -> str:
    """The parameters of ``target`` and their defaults, without types; ``bound``: without its ``self``."""
    try:
        parameters = list(inspect.signature(target).parameters.values())
    except (TypeError, ValueError):
        return ""
    out, star = [], False
    for p in parameters[1:] if bound else parameters:
        if p.kind is p.VAR_POSITIONAL or p.kind is p.VAR_KEYWORD:
            out.append(("*" if p.kind is p.VAR_POSITIONAL else "**") + p.name)
            star = True
            continue
        if p.kind is p.KEYWORD_ONLY and not star:
            out.append("*")
            star = True
        out.append(p.name if p.default is p.empty else f"{p.name}={_shown(p.default)}")
    return f"({', '.join(out)})"


def _shown(default: Any) -> str:
    """``default`` as text that is the same in every process."""
    if isinstance(default, (set, frozenset)):
        return "{" + ", ".join(sorted(map(repr, default))) + "}"
    return _ADDRESS.sub("...", repr(default))


def _ours(cls: type) -> Iterator[type]:
    return (base for base in cls.__mro__ if base.__module__.partition(".")[0] == "rational")


def _members(cls: type) -> set[str]:
    """What the reference shows of a class: its public members with a docstring of their own."""
    found = set()
    for base in _ours(cls):
        for name, member in vars(base).items():
            inner = getattr(member, "__func__", member)
            if (
                not name.startswith("_")
                and (inspect.isfunction(inner) or isinstance(inner, property))
                and inner.__doc__
            ):
                found.add(name)
    return found


def _lines(name: str, target: Any, members: set[str] | None) -> Iterator[str]:
    """``target`` and its ``members`` (``None``: all that the reference shows)."""
    if not inspect.isclass(target):
        yield name + (arguments(target) if callable(target) else "")
        return
    has_own = any("__init__" in vars(base) or "__new__" in vars(base) for base in _ours(target))
    yield name + (arguments(target) if has_own else "")
    for member in sorted(_members(target) if members is None else members):
        found = inspect.getattr_static(target, member)
        inner = getattr(found, "__func__", found)
        bound = not isinstance(found, staticmethod)
        yield f"{name}.{member}" + (arguments(inner, bound=bound) if inspect.isfunction(inner) else "")


def _names(option: re.Match[str] | None) -> set[str]:
    """The names that an option of a directive lists."""
    return {name.strip() for name in option[1].split(",")} - {""} if option else set()


def _reference() -> set[str]:
    """One line for each name in the API reference, and for its public members."""
    exported = {id(getattr(rational, name)): f"rational.{name}" for name in rational.__all__}
    lines: set[str] = set()

    def add(module: Any, name: str, members: set[str] | None, hidden: set[str]) -> None:
        target = getattr(module, name)
        if inspect.isclass(target):
            members = (_members(target) if members is None else members) - hidden
        lines.update(_lines(exported.get(id(target), f"{module.__name__}.{name}"), target, members))

    for kind, path, body in _DIRECTIVE.findall(REFERENCE.read_text(encoding="utf-8")):
        found, excluded = _MEMBERS.search(body), _EXCLUDED.search(body)
        listed = _names(found)
        hidden = _names(excluded)
        if kind == "module":
            module = importlib.import_module(path)
            if found and not listed:
                own = {n for n, t in vars(module).items() if getattr(t, "__module__", None) == path and t.__doc__}
                listed = {name for name in own if not name.startswith("_")}
            for name in listed:
                add(module, name, None, hidden)
            continue
        owner, _, name = path.rpartition(".")
        if kind == "method":
            owner, _, cls = owner.rpartition(".")
            add(importlib.import_module(owner), cls, {name}, hidden)
        else:
            add(importlib.import_module(owner), name, None if found and not listed else listed, hidden)
    return lines


def public_api() -> list[str]:
    """One line for each public name, sorted."""
    exported = (_lines(f"rational.{name}", getattr(rational, name), set()) for name in rational.__all__)
    return sorted(_reference().union(*exported))


def undocumented() -> list[str]:
    """Names that ``rational`` exports and the API reference does not have."""
    known = {line.partition("(")[0] for line in _reference()}
    return [name for name in rational.__all__ if f"rational.{name}" not in known]


if __name__ == "__main__":
    text = "\n".join(public_api()) + "\n"
    if "--write" in sys.argv[1:]:
        RECORD.write_text(text, encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(text)
