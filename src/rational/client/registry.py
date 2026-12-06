"""``ClientModules``: the compiled JavaScript of each client component class, compiled once."""

from __future__ import annotations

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
        """The module served as ``/_rational/c/<name>``."""
        return self._by_file.get(name)

    def origins(self) -> list[str]:
        """The other sites that compiled client code loads JavaScript modules from (``npm()``...)."""
        return sorted({origin for module in self._by_class.values() for origin in module.origins})

    def all(self) -> tuple[ClientModule, ...]:
        """Every module compiled so far (for static export)."""
        return tuple(self._by_class.values())
