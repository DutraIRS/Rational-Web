"""``ClientModules``: the compiled JavaScript of each client component class, compiled once."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..styling.compiler import StyleCompiler
    from .compiler import ClientModule


class ClientModules:
    """Client component modules by class, and by the file name the browser asks for."""

    def __init__(self, styles: StyleCompiler) -> None:
        self.styles = styles
        self._by_class: dict[type, ClientModule] = {}
        self._by_file: dict[str, ClientModule] = {}  # "<digest>.js" -> module
        self._compiling: set[type] = set()
        self._broken: set[type] = set()  # do not compile, and no page rendered them

    def get(self, cls: type) -> ClientModule | None:
        """The module of ``cls``, compiled on first use.

        ``None`` only while ``cls`` itself is being compiled (a component that creates itself).
        """
        module = self._by_class.get(cls)
        if module is None:
            if cls in self._compiling:
                return None
            from .compiler import compile_component

            self._compiling.add(cls)
            try:
                module = compile_component(cls, self.styles, self.get)
            finally:
                self._compiling.discard(cls)
            self._by_class[cls] = module
            self._by_file[module.path.rsplit("/", 1)[1]] = module
        return module

    def file(self, name: str) -> ClientModule | None:
        """The module served as ``/_rational/c/<name>``.

        The page that asks may come from another worker, or from this one before a restart, so the
        classes that no page rendered here are compiled before the answer is no.
        """
        if name not in self._by_file:
            self._compile_all()
        return self._by_file.get(name)

    def _compile_all(self) -> None:
        from .compiler import ClientCompileError
        from .component import ClientComponent

        for cls in _subclasses(ClientComponent):
            if cls not in self._by_class and cls not in self._broken:
                try:
                    self.get(cls)
                except ClientCompileError:  # the page that renders it says so
                    self._broken.add(cls)

    def origins(self) -> list[str]:
        """The other sites that compiled client code loads JavaScript modules from (``npm()``...)."""
        return sorted({origin for module in self._by_class.values() for origin in module.origins})

    def all(self) -> tuple[ClientModule, ...]:
        """Every module compiled so far (for static export)."""
        return tuple(self._by_class.values())


def _subclasses(cls: type) -> Iterator[type]:
    subclasses: list[type] = cls.__subclasses__()
    for subclass in subclasses:
        yield subclass
        yield from _subclasses(subclass)
