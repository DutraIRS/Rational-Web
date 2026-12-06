"""Which components a page view has mounted, at which identity path, and under which parent."""

from __future__ import annotations

import itertools
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .component import Component


class ComponentTree:
    """The mounted components of one page view, by id, by identity path and by parent."""

    def __init__(self) -> None:
        self.components: dict[str, Component] = {}
        self.paths: dict[str, str] = {}  # identity path ("page/Card#3") -> component id
        self.parent: dict[str, str | None] = {}
        self.children: dict[str, set[str]] = {}
        self._cids = itertools.count()

    def add(self, comp: Component, path: str, parent: str | None) -> str:
        """Give ``comp`` a new id on this page, at ``path`` under ``parent``, and return the id."""
        cid = f"c{next(self._cids)}"
        self.components[cid] = comp
        self.paths[path] = cid
        self.parent[cid] = parent
        return cid

    def remove(self, cid: str) -> Component | None:
        """Take the component ``cid`` out of the tree (not its descendants), and return it if it was there."""
        comp = self.components.pop(cid, None)
        if comp is None:
            return None
        self.children.pop(cid, None)
        parent = self.parent.pop(cid, None)
        if parent is not None and parent in self.children:
            self.children[parent].discard(cid)
        if comp.path is not None and self.paths.get(comp.path) == cid:
            del self.paths[comp.path]
        return comp

    def descendants(self, cid: str) -> set[str]:
        """The ids of every component below ``cid``."""
        out: set[str] = set()
        stack = list(self.children.get(cid, ()))
        while stack:
            child = stack.pop()
            if child not in out:
                out.add(child)
                stack.extend(self.children.get(child, ()))
        return out

    def has_ancestor_in(self, cid: str, ids: set[str]) -> bool:
        """Whether a component above ``cid`` is one of ``ids``."""
        parent = self.parent.get(cid)
        while parent is not None:
            if parent in ids:
                return True
            parent = self.parent.get(parent)
        return False
