"""JavaScript values in client code: elements (``self.canvas.current``), the page's globals (``browser``),
loaded modules, and what comes from them. Their attributes, items and calls are compiled as written,
with JavaScript's meaning, instead of through the runtime's Python semantics."""

from __future__ import annotations

import ast
import inspect
import json
from collections.abc import Iterator

from ..browser import Browser, Foreign, JSModule, is_js_annotation, new
from .base import js_name
from .core import FunctionCore

FOREIGN_KINDS = (ast.Name, ast.Attribute, ast.Call, ast.Subscript)


class ForeignCode(FunctionCore):
    """Finds the expressions that are JavaScript values and compiles them as JavaScript."""

    # -- which expressions are JavaScript values --------------------------------------------------------

    def is_foreign(self, node: ast.expr) -> bool:
        """True if ``node`` is a JavaScript value: ``browser...``, an element, a module, or what comes from one."""
        if isinstance(node, ast.Name):
            return self.foreign_name(node.id)
        if isinstance(node, ast.Attribute):
            return self.ref_of(node) is not None or self.is_foreign(node.value)
        if isinstance(node, ast.Call):
            if self.lookup(node.func) is new:
                return True
            if isinstance(node.func, ast.Attribute) and isinstance(self.marker(node.func.value), JSModule):
                return node.func.attr == "load"
            return self.is_foreign(node.func)
        if isinstance(node, ast.Subscript):
            return self.is_foreign(node.value)
        if isinstance(node, ast.Await):
            return self.is_foreign(node.value)
        return False

    def foreign_name(self, name: str) -> bool:
        """True if the name holds a JavaScript value here."""
        for scope, foreign in zip(reversed(self.scopes), reversed(self.foreign_scopes), strict=True):
            if name in scope:
                return name in foreign
        if name in self.local_names or name in self.loop_names:
            return name in self.foreign_names
        if self.method and name == "self":
            return False
        return isinstance(self.namespace.get(name), Foreign)

    def marker(self, node: ast.expr) -> Foreign | None:
        """The ``browser`` object or the module that a module-level name refers to, if it does."""
        if isinstance(node, ast.Name) and not self.is_local(node.id) and not (self.method and node.id == "self"):
            value = self.namespace.get(node.id)
            return value if isinstance(value, Foreign) else None
        return None

    def ref_of(self, node: ast.expr) -> str | None:
        """The ref's name when ``node`` is ``self.<ref>.current``."""
        if not (isinstance(node, ast.Attribute) and node.attr == "current"):
            return None
        inner = node.value
        if isinstance(inner, ast.Attribute) and self.is_self(inner.value) and inner.attr in self.module.refs:
            return inner.attr
        return None

    def find_foreign_locals(self) -> set[str]:
        """The function's variables that hold JavaScript values: its parameters annotated ``JSValue``, and the
        variables assigned (or looped over) a JavaScript value anywhere in it."""
        found = {
            name
            for name, param in inspect.signature(self.fn).parameters.items()
            if param.annotation is not param.empty and is_js_annotation(param.annotation)
        }
        self.foreign_names = found
        changed = True
        while changed:  # `a = browser.x` then `b = a.y`: b is found on a later pass when it comes first
            changed = False
            for target, value in _bindings(self.node):
                if value is None or self.is_foreign(value):
                    names = {t.id for t in ast.walk(target) if isinstance(t, ast.Name)}
                    if not names <= found:
                        found |= names
                        changed = True
        return found

    # -- compiling them ---------------------------------------------------------------------------------

    def foreign_js(self, node: ast.expr) -> str:
        """A JavaScript value's expression, compiled as written."""
        if isinstance(node, ast.Name):
            if self.is_local(node.id):
                return js_name(node.id)
            if isinstance(self.marker(node), Browser):
                return "globalThis"
            raise self.error(node, f"{node.id} is a JavaScript module: load it first, with {node.id}.load()")
        if isinstance(node, ast.Attribute):
            ref = self.ref_of(node)
            if ref is not None:
                return f"$rt.ref($c, {json.dumps(ref)})"
            return f"{self.foreign_js(node.value)}.{node.attr}"
        if isinstance(node, ast.Subscript):
            if isinstance(node.slice, ast.Slice):
                raise self.error(node, "slices of JavaScript values are not supported; call .slice() instead")
            return f"{self.foreign_js(node.value)}[{self.expr(node.slice)}]"
        if isinstance(node, ast.Call):
            return self.foreign_call(node)
        return self.expr(node)

    def foreign_call(self, node: ast.Call) -> str:
        """A call of a JavaScript function or method; keyword arguments become one options object, passed last."""
        if self.lookup(node.func) is new:
            if not node.args or isinstance(node.args[0], ast.Starred):
                raise self.error(node, "new() takes the constructor first: new(browser.Date)")
            constructor = self.expr(node.args[0])
            return f"new ({constructor})({self.foreign_arguments(node.args[1:], node.keywords)})"
        if isinstance(node.func, ast.Attribute):
            module = self.marker(node.func.value)
            if isinstance(module, JSModule):
                if node.args or node.keywords:
                    raise self.error(node, "load() takes no arguments")
                url = json.dumps(module.url)
                if module.origin is None:
                    return f"import($rt.url({url}))"
                self.module.origins.add(module.origin)
                return f"import({url})"
        return f"{self.foreign_js(node.func)}({self.foreign_arguments(node.args, node.keywords)})"

    def foreign_arguments(self, args: list[ast.expr], keywords: list[ast.keyword]) -> str:
        """Arguments of a JavaScript call: positional ones in order, then ``name=value`` ones as an object."""
        values = [self.given(a) for a in args]
        if keywords:
            if any(kw.arg is None for kw in keywords):
                raise self.error(keywords[0], "**options are not supported in a JavaScript call")
            values.append("{" + ", ".join(f"{json.dumps(kw.arg)}: {self.given(kw.value)}" for kw in keywords) + "}")
        return ", ".join(values)

    def given(self, node: ast.expr) -> str:
        """A value for a script. An error in a lambda that the script calls is reported, as in a method."""
        js = self.element(node)
        return f"$rt.scripted($c, {js})" if isinstance(node, ast.Lambda) else js

    def foreign_target(self, target: ast.Attribute | ast.Subscript) -> str:
        """The JavaScript reference that an assignment to an attribute or item of a JavaScript value sets."""
        if isinstance(target, ast.Subscript):
            if isinstance(target.slice, ast.Slice):
                raise self.error(target, "slice assignment is not supported in client code")
            return f"{self.foreign_js(target.value)}[{self.expr(target.slice)}]"
        return f"{self.foreign_js(target.value)}.{target.attr}"


_SCOPES = (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.FunctionDef, ast.AsyncFunctionDef)


def _bindings(fn: ast.AST) -> Iterator[tuple[ast.expr, ast.expr | None]]:
    """``(target, value)`` for each binding in a function body, outside lambdas and comprehensions;
    ``value`` is the iterable for a ``for`` loop, and ``None`` for a variable annotated ``JSValue``."""
    stack: list[ast.AST] = list(getattr(fn, "body", []))
    while stack:
        n = stack.pop()
        if isinstance(n, (*_SCOPES, ast.ClassDef)):
            continue
        yield from _binding(n)
        stack.extend(ast.iter_child_nodes(n))


def _binding(n: ast.AST) -> Iterator[tuple[ast.expr, ast.expr | None]]:
    if isinstance(n, ast.Assign):
        for target in n.targets:
            yield target, n.value
    elif isinstance(n, ast.AnnAssign):
        if is_js_annotation(ast.unparse(n.annotation)):
            yield n.target, None
        elif n.value is not None:
            yield n.target, n.value
    elif isinstance(n, (ast.NamedExpr, ast.For)):
        yield n.target, n.value if isinstance(n, ast.NamedExpr) else n.iter
