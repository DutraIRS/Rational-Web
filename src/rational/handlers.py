"""Which handler an event is for: the function, and the row or value it was made for.

An event can be on its way while the server draws the page again (a second click, a push). By then "the second
button" can be another row's, so a handler's id says what it is, not where it is::

    c4.3f09b1e.1~a77c02d      component . function and identity . number ~ values

* **Function and identity**: the code of the handler, and the identities it captured: an object or dict with an
  ``id``, a UUID, or a value whose name says that it is one (``id``, ``user_id``). ``lambda row=row: ...`` and
  ``partial(self.delete, row.id)`` capture such things, and so does a closure.
* **Number**: tells apart the handlers of one component for which the first part is the same.
* **Values**: everything else that was captured, such as a string or a number.

:class:`Handlers` keeps the handlers of a page view and finds the one an event was sent for. That is the same
function, for the same row, or none at all: another row that took its place never gets the event.

Both parts are hashed with a key of the page view, so the page does not tell a visitor what a handler captured.
The key is kept with the page's snapshot, and the name of a function does not depend on its line, so a page that
moves to another worker or to a new version of the app keeps its ids.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime
import enum
import functools
import hashlib
import secrets
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from decimal import Decimal
from types import BuiltinFunctionType, CodeType, FunctionType, MemberDescriptorType, MethodType, ModuleType
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import BaseModel

from . import markers
from .state import Binding

if TYPE_CHECKING:
    from .component import Component

_PLAIN = frozenset(
    {
        *(type(None), bool, int, float, complex, str, bytes, Decimal),
        *(datetime.date, datetime.datetime, datetime.time, datetime.timedelta),
    }
)
_ID_NAMES = ("id", "pk", "key", "uuid", "slug")
_ID_ENDINGS = tuple(f"_{name}" for name in _ID_NAMES)
_MAX_DEPTH = 6  # functions in functions, lists in lists
_MAX_VALUES = 64  # captured values looked at; a handler that holds a whole table is not told apart by it
_MAX_KNOWN = 20_000  # functions and types remembered


@dataclasses.dataclass(slots=True)
class Handler:
    """A registered handler of a page view."""

    component: Component
    call: Callable[..., Any]
    event: str
    group: str = ""  # the first parts of its id: its component, the keys around it, function and identity
    values: str = ""  # the last part
    named: bool = False  # it captured an identity
    whole: bool = True  # everything it captured is in the id


class Handlers(dict[str, Handler]):
    """The handlers of a page view by id, and which one an event was sent for."""

    def __init__(self) -> None:
        super().__init__()
        self._methods: dict[tuple[Any, str], str] = {}  # the name of each plain method: it never changes
        self.use_key(secrets.token_hex(16))
        self._of: dict[str, list[str]] = {}  # component id -> the ids of its handlers, in order
        self._before: dict[str, list[str]] = {}  # the same for the last render of a component that renders again
        self._resized: dict[str, set[str]] = {}  # component id -> groups that had another size in an earlier render

    def use_key(self, key: str) -> None:
        """Hash with ``key``: what the ids in the browser were made with, if the page was rebuilt."""
        self.key = key
        self._hash = hashlib.blake2b(key=key.encode(), digest_size=4)
        self._methods.clear()

    def _digest(self, parts: Sequence[str]) -> str:
        made = self._hash.copy()  # faster than starting from the key each time
        made.update("\0".join(parts).encode("utf-8", "surrogatepass"))
        return made.hexdigest()[:7]

    def add(self, handler: Handler, cid: str, scope: str, numbers: Counter[str]) -> str:
        """Register ``handler`` of the component ``cid`` and return its id.

        ``scope``: the keys of the elements around it. ``numbers`` counts the groups of this render.
        """
        who = self._name(handler)
        handler.group = group = f"{cid}.{scope}{who}"
        numbers[group] += 1
        hid = f"{group}.{numbers[group]}~{handler.values}"
        self[hid] = handler
        self._of.setdefault(cid, []).append(hid)
        return hid

    def _name(self, handler: Handler) -> str:
        """The function and identity of ``handler``; what else it captured is noted on it."""
        call, component = handler.call, handler.component
        method = None
        if type(call) is MethodType and call.__self__ is component and getattr(call, "__closure__", None) is None:
            method = (call.__func__, handler.event)
            if (known := self._methods.get(method)) is not None:
                return known
        reader = _Reader(component)
        reader.function(call, 0)
        who = self._digest((handler.event, *reader.code, "", *reader.ids))
        if method is not None:
            self._methods[method] = who
            return who
        handler.values = self._digest(reader.values) if reader.values else ""
        handler.named, handler.whole = bool(reader.ids), reader.whole
        return who

    def forget(self, cid: str) -> list[str]:
        """Drop the handlers of ``cid``, which renders again or goes away; the ids they had."""
        ids = self._of.pop(cid, [])
        groups = [self.pop(hid).group for hid in ids]
        if groups:
            self._before.setdefault(cid, groups)  # keep the one that was shown if a render fails half way
        return ids

    def rendered(self, cid: str, numbers: Counter[str]) -> list[list[Handler]]:
        """Compare a finished render of ``cid`` with the one before it.

        Returns the groups whose number of handlers changed though nothing in them says which is whose.
        """
        before = self._before.pop(cid, None)
        if before is None:
            return []
        changed = {group for group, n in Counter(before).items() if numbers.get(group, n) != n}
        if not changed:
            return []
        self._resized.setdefault(cid, set()).update(changed)
        members: dict[str, list[Handler]] = {}
        for hid in self._of.get(cid, ()):
            handler = self[hid]
            if handler.group in changed and not handler.named:
                members.setdefault(handler.group, []).append(handler)
        return [handlers for handlers in members.values() if _by_position(handlers)]

    def unmounted(self, cid: str) -> None:
        """Forget what was remembered about a component that is gone."""
        self._before.pop(cid, None)
        self._resized.pop(cid, None)

    def find(self, hid: str) -> str | None:
        """The id now of the handler that had the id ``hid`` when the event was sent; ``None`` if it is gone.

        An id that is not here any more may still have its handler:

        * its row moved: the group has one with the same values, and nothing else was captured;
        * what it captured changed, as with ``lambda text=self.text: self.add(text)`` after a key press. It is the
          same one only if it is the only one, or if it has an identity and the group stayed as it was.
        """
        if hid in self:
            return hid
        place, _, values = hid.partition("~")
        group, cid = place.rpartition(".")[0], place.partition(".")[0]
        members = [(i, h) for i in self._of.get(cid, ()) if (h := self[i]).group == group]
        for found, handler in members:
            if handler.whole and handler.values == values:
                return found
        if not members or group in self._resized.get(cid, ()):
            return None
        if len(members) == 1 or members[0][1].named:
            return next((i for i, _ in members if i.partition("~")[0] == place), None)
        return None


# -- what a handler captured ------------------------------------------------------------------------------------

_codes: dict[int, tuple[CodeType, str]] = {}  # by id(): hashing a code object reads all of it


def _code(code: CodeType) -> str:
    """A name for ``code`` that is the same in every process, and stays when the code around it changes.

    A function inside another one, such as a lambda, shares its name with others: what it does tells them apart.
    """
    known = _codes.get(id(code))
    if known is None:
        if len(_codes) >= _MAX_KNOWN:
            _codes.clear()
        name = code.co_qualname
        if "<" in name:
            name += hashlib.blake2b(_content(code).encode("utf-8", "surrogatepass"), digest_size=12).hexdigest()
        known = _codes[id(code)] = (code, name)
    return known[1]


def _content(code: CodeType) -> str:
    consts = [
        _content(const)
        if isinstance(const, CodeType)
        else repr(sorted(map(repr, const)) if isinstance(const, frozenset) else const)
        for const in code.co_consts
    ]
    names = (code.co_names, code.co_varnames, code.co_freevars)
    return f"{code.co_qualname}{code.co_code.hex()}{names}{consts}"


def _is_id(name: str) -> bool:
    return name in _ID_NAMES or name.endswith(_ID_ENDINGS)


class _Reader:
    """Reads what a function captured. It never calls anything, not even a property: a row can be a database
    object, and reading an attribute of one can send a query."""

    __slots__ = ("code", "component", "ids", "inside", "left", "values", "whole")

    def __init__(self, component: Component | None) -> None:
        self.component = component
        self.code: list[str] = []
        self.ids: list[str] = []
        self.values: list[str] = []
        self.whole = True
        self.left = _MAX_VALUES
        self.inside = False  # reading a captured list: what is in it is no identity of the handler

    def function(self, fn: Any, depth: int) -> None:
        """Add what ``fn`` is and what it captured."""
        kind = type(fn)
        if depth > _MAX_DEPTH:
            self.whole = False
        elif kind is FunctionType:
            self.code.append(f"{fn.__module__}.{_code(fn.__code__)}")
            wrapped = getattr(fn, markers.HANDLES, None)
            if wrapped is None:
                for name, value in _captured(fn):
                    self.value(name, value, depth + 1)
            else:  # one of the framework's own: what it checks is not what it is for
                self.code.append(f"field={wrapped[1]}")
                self.function(wrapped[0], depth + 1)
        elif kind is MethodType:
            self.value("", fn.__self__, depth + 1)
            self.method(fn.__func__, depth)
        elif issubclass(kind, functools.partial):
            self.function(fn.func, depth + 1)
            names = _argument_names(fn.func, len(fn.args))
            for name, value in (*zip(names, fn.args, strict=True), *fn.keywords.items()):
                self.value(name, value, depth + 1)
        else:
            self.code.append(getattr(fn, "__qualname__", kind.__qualname__))
            if not issubclass(kind, type):
                self.value("", fn.__self__ if kind is BuiltinFunctionType else fn, depth + 1)

    def method(self, fn: Any, depth: int) -> None:
        """Add which method ``fn`` is. What it holds is the same for every row, but a decorator's inner function,
        which many methods share, says whose it is only by the function it holds."""
        if type(fn) is not FunctionType:
            self.function(fn, depth + 1)
            return
        self.code.append(f"{fn.__module__}.{_code(fn.__code__)}")
        for _, value in _captured(fn):
            if type(value) is FunctionType:
                self.method(value, depth + 1)

    def value(self, name: str, value: Any, depth: int) -> None:
        """Add what tells ``value``, captured as ``name``, from another one."""
        if value is self.component:
            return
        self.left -= 1
        if self.left < 0 or depth > _MAX_DEPTH:
            self.whole = False
            return
        kind = type(value)
        (_readers.get(kind) or _reader_of(kind))(self, name, value, depth)

    # One of these reads each kind of value (see _reader_of).

    def plain(self, name: str, value: Any, depth: int) -> None:
        self._add(value is not None and _is_id(name), f"{name}={value!r}")

    def text(self, name: str, value: Any, depth: int) -> None:
        self.values.append(f"{name}={str.__str__(value)!r}")

    def uuid(self, name: str, value: Any, depth: int) -> None:
        self._add(True, f"{name}={value}")

    def member(self, name: str, value: Any, depth: int) -> None:
        self.values.append(f"{name}={type(value).__qualname__}.{value.name}")

    def called(self, name: str, value: Any, depth: int) -> None:
        self.function(value, depth)

    def bound(self, name: str, value: Any, depth: int) -> None:
        self.code.append(f"state={value.name}")
        self.value(name, value.component, depth)

    def definition(self, name: str, value: Any, depth: int) -> None:
        self.code.append(getattr(value, "__qualname__", value.__name__))

    def other_component(self, name: str, value: Any, depth: int) -> None:
        if value.cid is None:
            self.whole = False
        else:
            self.code.append(value.cid)  # whose method it is, not which row

    def row(self, name: str, value: Any, depth: int) -> None:
        for inner, item in zip(value._fields, value, strict=False):
            self.value(inner, item, depth + 1)

    def items(self, name: str, value: Any, depth: int) -> None:
        self._contents(name, ((name, item) for item in value), depth)

    def object(self, name: str, value: Any, depth: int) -> None:
        kind = type(value)
        fields = value if issubclass(kind, dict) else _attributes(value)
        identity = _id_of(kind, fields, value)
        if identity is not None:
            self._add(True, f"{kind.__qualname__}:{identity!r}")
        elif fields and (issubclass(kind, (dict, BaseModel)) or dataclasses.is_dataclass(kind)):
            self._contents(name, fields.items(), depth)
        else:
            self.whole = self.whole and fields is value  # an empty dict says all there is to say

    def _contents(self, name: str, fields: Iterable[tuple[Any, Any]], depth: int) -> None:
        self.values.append(f"{name}:")
        outside, self.inside = self.inside, True
        for inner, item in fields:
            self.value(inner if type(inner) is str else "", item, depth + 1)
            if self.left < 0:
                break
        self.inside = outside

    def _add(self, identity: bool, text: str) -> None:
        (self.ids if identity and not self.inside else self.values).append(text)


_ByKind = Callable[[_Reader, str, Any, int], None]
_readers: dict[type, _ByKind] = dict.fromkeys(_PLAIN, _Reader.plain)


def _reader_of(kind: type) -> _ByKind:
    """The method that reads values of the type ``kind``, found once: a page can have thousands of handlers."""
    kinds: tuple[tuple[Any, _ByKind], ...] = (
        (UUID, _Reader.uuid),
        (enum.Enum, _Reader.member),
        ((FunctionType, MethodType, BuiltinFunctionType, functools.partial), _Reader.called),
        (Binding, _Reader.bound),
        ((type, ModuleType), _Reader.definition),
        (str, _Reader.text),  # a subclass, such as a translated message
    )
    found = next((read for parents, read in kinds if issubclass(kind, parents)), _Reader.object)
    if found is _Reader.object:
        if hasattr(kind, "_rw_props"):
            found = _Reader.other_component
        elif hasattr(kind, "_fields") and issubclass(kind, Sequence):
            found = _Reader.row  # a named tuple, or a row of a query
        elif issubclass(kind, (list, tuple)):
            found = _Reader.items
    if len(_readers) >= _MAX_KNOWN:
        _readers.clear()
    _readers[kind] = found
    return found


def _captured(fn: FunctionType) -> list[tuple[str, Any]]:
    """The names and values that ``fn`` holds: its defaults and its closure."""
    code = fn.__code__
    found: list[tuple[str, Any]] = []
    if fn.__defaults__:
        found.extend(zip(code.co_varnames[code.co_argcount - len(fn.__defaults__) :], fn.__defaults__, strict=False))
    if fn.__kwdefaults__:
        found.extend(fn.__kwdefaults__.items())
    if fn.__closure__:
        for name, cell in zip(code.co_freevars, fn.__closure__, strict=True):
            try:
                found.append((name, cell.cell_contents))
            except ValueError:  # not assigned yet
                continue
    return found


def _argument_names(fn: Any, count: int) -> Sequence[str]:
    """The names of the first ``count`` parameters of ``fn``: what a ``partial`` filled in."""
    skip = 0
    if isinstance(fn, MethodType):
        fn, skip = fn.__func__, 1
    code = getattr(fn, "__code__", None)
    names = code.co_varnames[skip : code.co_argcount][:count] if code is not None else ()
    return (*names, *("",) * (count - len(names)))


def _attributes(value: Any) -> dict[str, Any]:
    try:
        found: dict[str, Any] = object.__getattribute__(value, "__dict__")
    except AttributeError:
        return {}
    return found


def _id_of(kind: type, fields: dict[str, Any], value: Any) -> Any:
    """The ``id`` (or ``pk``) of an object or dict, without running any code of its class."""
    for name in ("id", "pk"):
        found = fields.get(name)
        if found is None:
            slot = getattr(kind, name, None)
            if type(slot) is not MemberDescriptorType:
                continue
            with contextlib.suppress(AttributeError):  # not set
                found = slot.__get__(value)
        if found is not None and (type(found) in _PLAIN or issubclass(type(found), UUID)):
            return found
    return None


def _by_position(handlers: Sequence[Handler]) -> bool:
    """Whether only their order tells these handlers apart: what they captured is a row number, or unknown."""
    if not all(handler.whole for handler in handlers):
        return True
    return len(handlers) > 1 and all(i in _numbers(handler) for i, handler in enumerate(handlers))


def _numbers(handler: Handler) -> set[int]:
    reader = _Reader(handler.component)
    reader.function(handler.call, 0)
    texts = (value.partition("=")[2] for value in reader.values)
    return {int(text) for text in texts if text.isdecimal()}
