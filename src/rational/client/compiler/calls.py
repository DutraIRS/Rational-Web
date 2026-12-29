"""Calls: builtins, methods of str, list and dict, the component's own methods, ``self.remote()``,
module-level helpers, and client components created in the browser."""

from __future__ import annotations

import ast
import asyncio
import builtins
import inspect
import json

from ... import markers
from ...component import Component
from ...events import ClientOp, ops_json
from ...state import json_plain
from .base import js_name, module_key
from .core import FunctionCore
from .tables import (
    BUILTINS,
    CONSTANT_OPS,
    FUNCTIONS,
    METHODS,
    SERVER_ONLY,
    TYPES,
    VARARGS,
    is_op,
    is_template_function,
    is_user_function,
)

OP_MARK = "\ue002"  # around the number of an argument that is only known in the browser, while an operation is built


class Calls(FunctionCore):
    """Compiles calls: builtins, methods of values, methods of the component, helpers and components."""

    def call(self, node: ast.Call) -> str:
        """Compile a call: of a method of ``self`` or of a runtime value, of a local callable, or of a known thing."""
        func = node.func
        if isinstance(func, ast.Attribute):
            if self.is_self(func.value):
                return self.self_call(func.attr, node)
            if not self.is_static(func.value) or (
                func.attr in METHODS and isinstance(self.evaluate(func.value), (str, list, tuple, dict))
            ):
                return self.method_call(func, node)  # of a local value, or of constant data: ", ".join(names)
        elif isinstance(func, ast.Name) and self.is_local(func.id):
            return f"$rt.callable({js_name(func.id)})({', '.join(self.positional(node))})"
        return self.known_call(node)

    def known_call(self, node: ast.Call) -> str:
        """A call of something the compiler can look up now: a builtin, a known function, a component..."""
        func = node.func
        target = self.lookup(func)
        if target is None and isinstance(func, ast.Name) and func.id not in self.namespace:
            raise self.error(node, f"name {func.id!r} is not defined")
        if isinstance(func, ast.Name) and target is getattr(builtins, func.id, None) and func.id not in self.namespace:
            return self.builtin(func.id, node)
        if target in FUNCTIONS:
            js, params = FUNCTIONS[target]
            args = self.arguments(node, params)
            return f"$rt.sleep($c, {args})" if target is asyncio.sleep else f"{js}({args})"
        if isinstance(target, type) and issubclass(target, Component):
            return self.island(target, node)
        if is_template_function(target):
            return self.template(node, target)
        if is_user_function(target):
            name = self.module.helper(target)
            return f"{name}($c, {self.arguments(node, tuple(inspect.signature(target).parameters))})"
        if self.is_static(node):
            return self.static(node)
        raise self.error(node, f"{ast.unparse(func)}() cannot be called in client code")

    def ops_js(self, node: ast.Call) -> str:
        """The operations given to ``self.run_js(...)``, as the JavaScript list the browser runtime runs.

        Raises ``ClientCompileError`` for an argument that is not a ``js.*`` operation.
        """
        if node.keywords:
            raise self.error(node, "run_js() takes js.* operations")
        items: list[str] = []
        for arg in node.args:
            if self.is_static(arg):
                op = self.evaluate(arg)
                if not isinstance(op, ClientOp):
                    raise self.error(node, "run_js() takes js.* operations")
                items.append(ops_json([op])[1:-1])
            elif isinstance(arg, ast.Call) and self.is_op_call(arg):
                items.append(self.op_js(arg))
            else:
                raise self.error(node, "run_js() takes js.* operations")
        return f"[{','.join(items)}]"

    def is_op_call(self, node: ast.Call) -> bool:
        """True for a call of a ``js.*`` operation, whatever its arguments."""
        return is_op(self.lookup(node.func))

    def op_js(self, node: ast.Call) -> str:
        """A ``js.*`` operation with arguments only known in the browser (``js.set_locale(tag)``), as the
        JavaScript of the list the browser runtime reads.

        The operation is built now, with a mark in place of each such argument, so every argument lands where
        the operation puts it; the marks then give way to the arguments' JavaScript.

        Raises ``ClientCompileError`` for an operation that needs constant arguments (``CONSTANT_OPS``), and
        for arguments the operation does not take.
        """
        fn = self.lookup(node.func)
        name = ast.unparse(node.func)
        if fn.__name__ in CONSTANT_OPS:
            raise self.error(node, f"{name}() needs constant arguments in client code")
        runtime: list[str] = []

        def value(arg: ast.expr) -> object:
            if isinstance(arg, ast.Starred):
                raise self.error(node, "*arguments are not supported in this call")
            if self.is_static(arg):
                return self.evaluate(arg)
            runtime.append(self.expr(arg))
            return f"{OP_MARK}{len(runtime) - 1}{OP_MARK}"

        args = [value(a) for a in node.args]
        kwargs = {str(kw.arg): value(kw.value) for kw in node.keywords}
        if any(kw.arg is None for kw in node.keywords):
            raise self.error(node, "**arguments are not supported in this call")
        try:
            payload = ops_json([fn(*args, **kwargs)])[1:-1]
        except (TypeError, ValueError) as exc:
            raise self.error(node, f"{name}(): {exc}") from exc
        for index, js in enumerate(runtime):
            mark = json.dumps(f"{OP_MARK}{index}{OP_MARK}")
            if payload.count(mark) != 1:  # pragma: no cover - every operation left passes its arguments through
                raise self.error(node, f"{name}() needs constant arguments in client code")
            payload = payload.replace(mark, js)
        return payload

    def positional(self, node: ast.Call) -> list[str]:
        """The arguments of a call as JavaScript.

        Raises ``ClientCompileError`` if the call has keyword arguments.
        """
        if node.keywords:
            raise self.error(node, "keyword arguments need a function whose signature the compiler knows")
        return [self.element(a) for a in node.args]

    def arguments(self, node: ast.Call, params: tuple[str, ...]) -> str:
        """Positional and keyword arguments mapped onto ``params``' positions, as a JavaScript argument list."""
        return ", ".join(self.argument_values(node, params))

    def argument_values(self, node: ast.Call, params: tuple[str, ...]) -> list[str]:
        """One JavaScript expression per parameter (``undefined`` where nothing was passed), trailing gaps dropped."""
        if any(isinstance(a, ast.Starred) for a in node.args):
            raise self.error(node, "*arguments are not supported in this call")
        if len(node.args) > len(params):
            raise self.error(node, f"too many arguments (at most {len(params)})")
        values = [self.expr(a) for a in node.args] + ["undefined"] * (len(params) - len(node.args))
        for kw in node.keywords:
            if kw.arg is None or kw.arg not in params:
                raise self.error(kw, f"unexpected keyword argument {kw.arg!r}")
            index = params.index(kw.arg)
            if index < len(node.args):
                raise self.error(kw, f"{kw.arg} given twice")
            values[index] = self.expr(kw.value)
        while values and values[-1] == "undefined":
            values.pop()
        return values

    def builtin(self, name: str, node: ast.Call) -> str:
        """Compile a call of the Python builtin ``name`` to its JavaScript counterpart.

        Raises ``ClientCompileError`` for a builtin that is not available in client code.
        """
        if name in BUILTINS:
            js, params = BUILTINS[name]
            return f"{js}({self.arguments(node, params)})"
        if name in VARARGS:
            if node.keywords:
                raise self.error(node, f"{name}() keyword arguments are not supported in client code")
            return f"{VARARGS[name]}({', '.join(self.element(a) for a in node.args)})"
        if name in ("min", "max"):
            options = {kw.arg: self.expr(kw.value) for kw in node.keywords if kw.arg in ("key", "default")}
            if len(options) != len(node.keywords):
                raise self.error(node, f"{name}() takes key= and default= keywords")
            items = (
                self.expr(node.args[0])
                if len(node.args) == 1
                else "[" + ", ".join(self.expr(a) for a in node.args) + "]"
            )
            opts = "{" + ", ".join(f"{k}: {v}" for k, v in options.items()) + "}"
            return f"$rt.{name}({items}, {opts})"
        if name == "dict":
            parts = [f"...$rt.dict({self.expr(a)})" for a in node.args]
            parts += [f"{json.dumps(kw.arg)}: {self.expr(kw.value)}" for kw in node.keywords if kw.arg]
            return "{" + ", ".join(parts) + "}"
        if name == "isinstance":
            if len(node.args) != 2:
                raise self.error(node, "isinstance() takes two arguments")
            kinds = self.type_names(node.args[1])
            return f"$rt.isinstance({self.expr(node.args[0])}, {json.dumps(kinds)})"
        raise self.error(node, f"{name}() is not available in client code")

    def type_names(self, node: ast.expr) -> list[str]:
        """The runtime type names for the class, or tuple of classes, given to ``isinstance``.

        Raises ``ClientCompileError`` for any other class.
        """
        targets = node.elts if isinstance(node, ast.Tuple) else [node]
        out = []
        for t in targets:
            found = self.lookup(t)
            kind = TYPES.get(found) if isinstance(found, type) else None
            if kind is None:
                raise self.error(t, "isinstance() in client code checks int, float, str, bool, list, tuple and dict")
            out.append(kind)
        return out

    def method_call(self, func: ast.Attribute, node: ast.Call) -> str:
        """A method of a ``str``, ``list`` or ``dict`` value, such as ``items.append(x)``, through the runtime.

        Raises ``ClientCompileError`` for a method client code does not have.
        """
        params = METHODS.get(func.attr)
        if params is None:
            raise self.error(func, f".{func.attr}() is not available in client code")
        args = self.arguments(node, params)
        return f"$rt.m({self.expr(func.value)}, {json.dumps(func.attr)}{', ' + args if args else ''})"

    def self_call(self, name: str, node: ast.Call) -> str:
        """A call of ``self.name(...)``: ``remote``, ``navigate``, ``touch``, ``run_js``, a method or a prop."""
        module = self.module
        if name == "remote":
            return self.remote(node)
        if name == "navigate":
            return f"$rt.navigate({self.arguments(node, ('url',))})"
        if name == "touch":
            return "$rt.touch($c)"
        if name == "t":
            return self.translate(node)
        if name == "run_js":
            return f"$rt.runjs($c, {self.ops_js(node)})"
        if name in module.methods:
            fn = module.methods[name]
            params = tuple(inspect.signature(fn).parameters)[1:]
            return (
                f"{module.method(name)}($c{', ' if node.args or node.keywords else ''}{self.arguments(node, params)})"
            )
        if name in module.props:
            return f"$rt.callable($c.p.{name})({', '.join(self.positional(node))})"
        if name in SERVER_ONLY:
            raise self.error(node, f"self.{name}() is only available on the server, not in client code")
        raise self.error(node, f"{module.cls.__name__} has no method {name}()")

    def translate(self, node: ast.Call) -> str:
        """``self.t(key, **params)``: the message in the visitor's language, looked up in the browser.

        Raises ``ClientCompileError`` unless the key is the one positional argument and the params are named.
        """
        if len(node.args) != 1 or isinstance(node.args[0], ast.Starred) or any(k.arg is None for k in node.keywords):
            raise self.error(node, 'self.t() takes the key, then named parameters: self.t("items", count=n)')
        key = node.args[0]
        if isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value.startswith("rw."):
            from ...messages import MESSAGES

            if key.value in MESSAGES:
                self.module.english.add(key.value)
        self.module.translates = True
        params = ", ".join(f"{json.dumps(k.arg)}: {self.expr(k.value)}" for k in node.keywords)
        return f"$rt.t({self.expr(key)}, {{{params}}})"

    def remote(self, node: ast.Call) -> str:
        """``self.remote(Service.method, ...)``, a request to that method's route from the browser.

        Raises ``ClientCompileError`` unless the first argument is a ``@remote`` method of a registered service.
        """
        if not node.args:
            raise self.error(node, "self.remote() takes the service method first: self.remote(Service.method, ...)")
        method = self.lookup(node.args[0])
        spec = getattr(method, markers.REMOTE, None)
        service = getattr(method, markers.SERVICE, None)
        if spec is None or service is None:
            raise self.error(node, f"{ast.unparse(node.args[0])} is not a @remote method of a registered service")
        from ...backend.services import service_slug

        params = tuple(inspect.signature(method).parameters)[1:]
        call = ast.Call(func=node.func, args=node.args[1:], keywords=node.keywords)
        ast.copy_location(call, node)
        values = self.argument_values(call, params)
        named = []
        for param, value in zip(params, values, strict=False):
            if value != "undefined":
                named.append(f"{json.dumps(param)}: {value}")
        target = {
            "service": service_slug(service),
            "method": method.__name__.replace("_", "-"),
            "verb": spec.method,
            "path": spec.path,
        }
        return f"$rt.remote($c, {json.dumps(target)}, {{{', '.join(named)}}})"

    # -- islands -------------------------------------------------------------------------------------

    def island(self, cls: type[Component], node: ast.Call) -> str:
        """A client component created by this one, in the browser."""
        cls = client_class(cls)
        if not getattr(cls, "_rw_client", False):
            raise self.error(
                node,
                f"{cls.__name__} is a server component; a client component can only create client components "
                "(pass server components in as children instead)",
            )
        self.module.children[cls] = None
        child = self.module.modules(cls)
        if child is not None and child.mount_error:
            raise self.error(
                node,
                f"{cls.__name__} is created in the browser here, but its mount() cannot run there:\n"
                f"{child.mount_error}",
            )
        props: list[str] = []
        key = style = "null"
        for kw in node.keywords:
            if kw.arg is None:
                raise self.error(kw, "**props are not supported in client code")
            if kw.arg == "key":
                key = f"$rt.str({self.expr(kw.value)})"
            elif kw.arg == "style":
                if not self.is_static(kw.value):
                    raise self.error(kw, "style= must be a constant Style in client code")
                value = self.evaluate(kw.value)
                style = "null" if value is None else json.dumps(self.module.style_class(value))
            elif kw.arg in cls._rw_props:
                props.append(f"{json.dumps(kw.arg)}: {self.prop_value(kw.value)}")
            else:
                raise self.error(kw, f"{cls.__name__} has no prop {kw.arg!r}")
        given = {kw.arg for kw in node.keywords}
        missing = [n for n, d in cls._rw_props.items() if n not in given and repr(d) == "REQUIRED"]
        if missing:
            raise self.error(node, f"{cls.__name__}() is missing required prop(s): {', '.join(missing)}")
        left_out = {n: d for n, d in cls._rw_props.items() if n not in given and json_plain(d)}
        props += [f"{json.dumps(n)}: {self.value_js(d, node)}" for n, d in left_out.items()]
        slot = "[" + ", ".join(self.element(a) for a in node.args) + "]"
        return f"$rt.island($c, {json.dumps(module_key(cls))}, {{{', '.join(props)}}}, {slot}, {key}, {style})"

    def prop_value(self, node: ast.expr) -> str:
        """A prop given to a client component created here.

        The component may call a method or a lambda itself, with any arguments, or use it as an event handler, which
        gets the event's value by the rule in ``handler``. So it is given both.
        """
        value = self.expr(node)
        method = isinstance(node, ast.Attribute) and self.is_self(node.value) and node.attr in self.module.methods
        if not method and not isinstance(node, ast.Lambda):
            return value
        on_event = self.handler(node)
        return value if on_event == value else f"$rt.callback({value}, {on_event})"


def client_class(cls: type[Component]) -> type[Component]:
    """The class client code creates for ``cls``: its version for the browser if it has one (SortableList)."""
    twin = getattr(cls, "_rw_client_twin", None)
    return twin() if twin is not None else cls
