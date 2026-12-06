"""The scripts one page view loads: the modules of its client components, and others such as a CAPTCHA's."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .client.compiler import ClientModule
    from .runtime import PageRuntime
    from .styling.style import Style


class PageScripts:
    """What a page view's browser must load, in order, and what it still needs once the page is served."""

    def __init__(self, runtime: PageRuntime) -> None:
        self._runtime = runtime
        self.modules: dict[str, ClientModule] = {}  # compiled client components, by script path
        self.others: list[str] = []  # absolute URLs besides those (a CAPTCHA widget's)
        self._new: list[str] = []  # needed since the page was served: the next batch tells the browser

    def use_module(self, module: ClientModule) -> None:
        """Ship ``module`` (its script and every style it may need), and the modules it creates in the browser."""
        if module.path in self.modules:
            return
        runtime = self._runtime
        app = runtime.context.require_app("a client component")
        if runtime.served:
            if not self.modules:  # the first one on this page: the island runtime comes first
                self._new.append(app.islands_src)
            self._new.append(module.path)
        self.modules[module.path] = module
        for style in module.styles:  # the browser may render any of its states without asking the server
            runtime.sheet.use(style)
        for child in module.children:
            child_module = app.client_module(child)
            if child_module is not None:
                self.use_module(child_module)

    def use(self, src: str) -> None:
        """Load the script at the absolute URL ``src`` on this page, once."""
        if src not in self.others:
            self.others.append(src)
            if self._runtime.served:
                self._new.append(src)

    def in_document(self, base: str) -> list[str]:
        """The scripts of the page's HTML, in order: the island runtime and modules under ``base``, then others."""
        app = self._runtime.context.app
        islands = [app.islands_src, *self.modules] if app is not None and self.modules else []
        return [*(base + src for src in islands), *self.others]

    def take_new(self, base: str) -> list[str]:
        """The scripts that became necessary after the page was served, once each."""
        scripts, self._new = self._new, []
        return [src if "://" in src else base + src for src in scripts]

    def module_styles(self) -> Iterator[Style]:
        """Every style the client components' modules may need, which rendering alone does not gather."""
        for module in self.modules.values():
            yield from module.styles
