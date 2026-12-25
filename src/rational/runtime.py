"""``PageRuntime``: one live page view held on the server.

It renders the component tree, registers event handlers under opaque ids, records which components read
which state, and on each event rerenders dirty components into patches. Three parts live in their own
classes: :class:`~rational.componenttree.ComponentTree` (what is mounted where),
:class:`~rational.pagescripts.PageScripts` (the scripts the browser loads) and
:class:`~rational.pagetasks.PageTasks` (background tasks).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import secrets
from collections import Counter
from collections.abc import Callable, Coroutine
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from . import markers
from ._tracking import Cell, Frame, current_frame
from .binding import bind_payload, check_signature
from .bots import check_submit
from .choices import check_choices, find_form
from .component import Component, Page
from .componenttree import ComponentTree
from .concurrency import invoke, maybe_await
from .diff import diff
from .errors import PASS_THROUGH, RationalError
from .events import ops_json, throttle_ms
from .filetypes import UploadRule
from .handlers import Handler, Handlers
from .limits import client_network
from .messages import Message
from .pagescripts import PageScripts
from .pagetasks import PageTasks
from .push import Batch, PushChannel
from .rendering.builder import h, normalize_children
from .rendering.html import to_html
from .rendering.nodes import AttrValue, Node, RawHTML, TextNode, is_url_attribute, with_base
from .state import call_watcher, check_page_state, restorable, values_equal
from .storage import UploadedFile
from .styling.compiler import StyleSheet
from .styling.style import merge
from .wire import PROTOCOL_VERSION

if TYPE_CHECKING:
    from .access import Auth
    from .client.compiler import ClientModule
    from .context import Context

MAX_FLUSH_PASSES = 8
MAX_PAGE_STYLES = 2_000  # style classes a page view gathers before its style sheet starts again

log = logging.getLogger("rational")
_warned_rows: set[tuple[type, str]] = set()  # the lists that --dev has told about, once each


class StaleHandlerError(RationalError):
    """An event names a handler this page view no longer has: the browser holds an older page."""

    status = 409
    code = "stale"

    def default_message(self) -> str:
        """The translatable "reload the page" text."""
        return Message("rw.event.stale_handler")


class PageRuntime:
    """One page view: its components, handlers, state dependencies and what the browser still needs to hear."""

    def __init__(self, page: Page, context: Context, sheet: StyleSheet) -> None:
        self.id = secrets.token_urlsafe(18)
        self.page = page
        self.context = context
        self.sheet = sheet
        self.session = context.peek_session()
        self.address = client_network(context.client_address)  # who opened it, for the quota per address
        self.base = ""  # the root path its URLs live under (set by whoever serves the page)
        self.tree = ComponentTree()
        self.components = self.tree.components  # the same dicts, under the names the rest of the code uses
        self.paths = self.tree.paths
        self.parent = self.tree.parent
        self.children = self.tree.children
        self.rendered: dict[str, Node] = {}  # last resolved tree per component, for fine-grained diffs
        self.resync = False  # the browser is out of sync: the next flush sends full morphs
        self.handlers = Handlers()
        self.upload_rules: dict[str, UploadRule] = {}  # by handler id: the file inputs this page rendered
        self.deps: dict[Cell, set[str]] = {}
        self.component_deps: dict[str, set[Cell]] = {}
        self.page_state: dict[str, Any] = {}
        # @watch: cell -> (component id, method, state name) in order, and calls waiting for the next flush.
        self.watchers: dict[Cell, dict[tuple[str, str, str], None]] = {}
        self.component_watches: dict[str, list[tuple[Cell, tuple[str, str, str]]]] = {}  # what each component follows
        self.pending_watch: dict[tuple[str, str, str], Any] = {}  # first old value wins (batched)
        self.origin: tuple[str, dict[str, str]] | None = None  # route path and its params, for snapshots
        self.restore: dict[str, dict[str, Any]] = {}  # saved component state by path, applied while resuming
        self.resuming = False  # being rebuilt from a snapshot: saved page state must still fit the code
        self.auth: Auth | None = None  # the route's auth=, checked again on every event and stream
        self.dirty: set[str] = set()
        self.actions: list[dict[str, Any]] = []
        self.revision = 0
        self.changes = 0  # state or props changed: what computed values remember having seen
        self.session_revision = -1
        self.interactive = False  # server handlers or tasks: the page keeps a view on the server
        self.scripted = False  # what only the browser runtime does: client operations, menu keys
        self.lock = asyncio.Lock()
        self._visited: dict[str, Node | None] = {}  # the components of this render, and their trees once resolved
        # Server push: background tasks mutate state, and the pusher streams the resulting patches.
        self.seq = 0  # bumped for every batch of patches sent, over HTTP or the stream
        self.served = False  # the page HTML has been delivered to the browser
        self.snapshot_kept = False  # its snapshot is stored for the full time (the page has been used)
        self._styles_in_use = 0  # style classes the page used when its style sheet last started again
        self.closed = False
        self.wants_stream = False
        self.background = PageTasks(self)
        self.scripts = PageScripts(self)
        self.push = PushChannel(self)

    @property
    def tasks(self) -> dict[asyncio.Task[None], str]:
        """The running background tasks, and the id of the component that owns each."""
        return self.background.running

    @property
    def islands(self) -> dict[str, ClientModule]:
        """The compiled client component modules this page uses, by script path."""
        return self.scripts.modules

    @property
    def page_scripts(self) -> list[str]:
        """The absolute URLs this page loads besides its client components' modules."""
        return self.scripts.others

    # -- rendering -------------------------------------------------------------------

    async def render_page(self) -> Node:
        """Render the whole page for the first time."""
        node = await self._render_component(self.page, "page", None)
        self._remember()
        self._use_root_style()
        self.sync_session_revision()
        self.pending_watch.clear()  # initial values are not changes
        return node

    def _use_root_style(self) -> None:
        """Style ``<html>`` as the page asks (``root_style``), over what the app sets for every page."""
        own = getattr(self.page, "root_style", None)
        if own is not None:
            app = self.context.app
            self.sheet.use_root(own if app is None or app.root_style is None else app.root_style | own)

    def _shown(self, cid: str) -> Node | None:
        """What the browser shows of a component: the tree it last rendered, with the latest one of each nested one."""
        node = self.rendered.get(cid)
        return self._assemble(node) if node is not None and self.children.get(cid) else node

    def _assemble(self, node: Node, root: bool = True) -> Node:
        """``node`` with nested components replaced by their latest trees (they re-render on their own)."""
        if not root and node.attrs and node.attrs[-1][0] == "data-rw-c":  # _render_component adds it, last
            node = self.rendered.get(str(node.attrs[-1][1]), node)
        if not any(isinstance(c, Node) for c in node.children):
            return node
        kids = tuple(self._assemble(c, False) if isinstance(c, Node) else c for c in node.children)
        return replace(node, children=kids)

    def _remember(self) -> None:
        """Record the tree of every component of the render that just ended, to compare the next one with.

        Only once it has ended: the browser gets nothing of a render that fails.
        """
        self.rendered.update((cid, node) for cid, node in self._visited.items() if node is not None)

    async def rerender(self, component: Component) -> Node:
        """Render ``component`` again, and unmount the components it no longer renders."""
        if component.cid is None or component.path is None:
            raise RuntimeError(f"{type(component).__name__} is not mounted on this page")
        before = self.tree.descendants(component.cid)
        self._visited = {}
        node = await self._render_component(component, component.path, self.parent[component.cid])
        for cid in before - self._visited.keys():
            self._unmount(cid)
        self._remember()
        return node

    async def _render_component(self, comp: Component, path: str, parent: str | None) -> Node:
        comp = await self._mount_or_reuse(comp, path, parent)
        cid = _mounted(comp)
        if cid in self._visited:
            raise ValueError(f"duplicate component identity {path!r}; give siblings distinct key= values")
        self._visited[cid] = None
        self._forget_render(cid)
        if parent is not None:
            self.children.setdefault(parent, set()).add(cid)

        frame = Frame(self, comp)
        try:
            resolved = await self._output(comp, frame, path)
        except PASS_THROUGH:
            raise
        except Exception as exc:
            if not getattr(comp, "_rw_catches", False):
                raise
            resolved = await self._caught(comp, frame, path, exc)
        unclear = self.handlers.rendered(cid, frame.handlers)
        if unclear and self.context.app is not None and self.context.app.debug:
            _warn_about_rows(comp, unclear)
        marked = self._visited[cid] = replace(resolved, attrs=(*resolved.attrs, ("data-rw-c", cid)))
        return marked

    async def _caught(self, boundary: Component, frame: Frame, path: str, error: Exception) -> Node:
        """An error boundary's child failed to render: drop what it mounted, and render its fallback."""
        cid = _mounted(boundary)
        log.error("%s caught an error; it shows its fallback", type(boundary).__name__, exc_info=error)
        for child in self.tree.descendants(cid):
            self._unmount(child)
            self._visited.pop(child, None)
        self._forget_render(cid)
        frame.handlers.clear()
        boundary.caught(error)  # type: ignore[attr-defined]
        await self._report(boundary, error)
        return await self._output(boundary, frame, path)

    async def _output(self, comp: Component, frame: Frame, path: str) -> Node:
        """What ``comp`` renders, resolved: its components rendered and its handlers registered."""
        token = current_frame.set(frame)
        client = comp._rw_client
        children = comp.children
        if client and children:
            comp.children = (h("rw-slot", *children),)  # server-rendered children, kept as they are in the browser
        try:
            output = await maybe_await(comp.render())
            items = normalize_children([output])
        except Exception as exc:
            if not any(n.startswith("while rendering") for n in getattr(exc, "__notes__", [])):
                exc.add_note(f"while rendering {type(comp).__name__} at {path}")
            raise
        finally:
            current_frame.reset(token)
            comp.children = children

        if len(items) == 1 and isinstance(items[0], Node):
            root = items[0]
            if comp.style is not None and not client:
                root = replace(root, style=merge(root.style, comp.style))
        else:
            root = Node("div", children=tuple(items), style=None if client else comp.style)
        resolved = await self._resolve_node(root, frame, Counter(), client=client)
        if client:
            resolved = self._island(comp, resolved)
        return resolved

    def _island(self, comp: Component, root: Node) -> Node:
        """Wrap a client component's first render with what the browser needs to take it over."""
        app = self.context.require_app("a client component")
        module = app.client_module(type(comp))
        if module is None:
            raise RuntimeError(f"{type(comp).__name__} renders itself while being compiled")
        self.scripts.use_module(module)
        attrs: list[tuple[str, AttrValue]] = [
            ("data-rw-island", module.key),
            ("data-rw-uid", str(comp.cid)),
            ("data-rw-props", _island_json(comp, {n: getattr(comp, n) for n in comp._rw_props}, "props")),
            ("data-rw-state", _island_json(comp, comp._rw_state, "state")),
        ]
        if comp.style is not None and comp.style:
            extra = self.sheet.use(comp.style)
            attrs.append(("data-rw-class", extra))
            own = str(root.attr("class") or "")
            rest = tuple((n, v) for n, v in root.attrs if n != "class")
            root = replace(root, attrs=(("class", f"{own} {extra}".strip()), *rest))
        return Node("rw-island", attrs=tuple(attrs), children=(root,))

    def use_script(self, src: str) -> None:
        """Load the script at the absolute URL ``src`` on this page, once."""
        self.scripts.use(src)

    def document_scripts(self, base: str) -> list[str]:
        """The scripts of the page's HTML, in order."""
        return self.scripts.in_document(base)

    def take_scripts(self, base: str) -> list[str]:
        """Scripts that became necessary after the page was served (once each)."""
        return self.scripts.take_new(base)

    async def _mount_or_reuse(self, comp: Component, path: str, parent: str | None) -> Component:
        existing_cid = self.paths.get(path)
        if existing_cid is not None:
            existing = self.components[existing_cid]
            if existing is comp:
                return comp
            if type(existing) is type(comp) and comp.cid is None:
                existing._rw_adopt(comp)
                return existing
            self._unmount(existing_cid)
        if comp.cid is not None:
            raise ValueError(f"{comp!r} is already mounted elsewhere; create a new instance")
        cid = self.tree.add(comp, path, parent)
        comp.cid, comp.path, comp._rw_runtime = cid, path, self
        saved = self.restore.get(path)
        if saved:  # resuming from a snapshot: only state that still fits this component's code
            comp._rw_state.update(restorable(comp, saved["type"], saved["state"]))
        if self.resuming:
            check_page_state(comp, self.page_state)
        await maybe_await(comp.mount())
        self._register_watchers(comp)  # after mount: what mount sets is the starting point, not a change
        return comp

    def _register_watchers(self, comp: Component) -> None:
        for name, methods in type(comp)._rw_watchers.items():
            cell = getattr(type(comp), name)._locate(comp)[2]
            for method in methods:
                watcher = (str(comp.cid), method, name)
                self.watchers.setdefault(cell, {})[watcher] = None
                self.component_watches.setdefault(str(comp.cid), []).append((cell, watcher))

    async def run_watchers(self) -> None:
        """Call the @watch methods of state that changed, until they stop changing state."""
        for _ in range(MAX_FLUSH_PASSES):
            if not self.pending_watch:
                return
            batch, self.pending_watch = self.pending_watch, {}
            for (cid, method, name), old in batch.items():
                comp = self.components.get(cid)
                if comp is None:
                    continue
                new = getattr(comp, name)
                if values_equal(new, old):
                    continue
                await maybe_await(call_watcher(getattr(comp, method), new, old))
        raise RuntimeError("@watch methods keep changing the state they watch")

    async def _resolve(
        self, items: tuple[Any, ...], frame: Frame, counts: Counter[str], client: bool = False, scope: str = ""
    ) -> list[Any]:
        """``scope``: the keyed elements around ``items``, for the ids of the handlers inside (see ``_register``)."""
        out: list[Any] = []
        owner = frame.component
        group = 0  # which of the component's lists of keyed elements this is, once there is one
        for item in items:
            if isinstance(item, Component):
                if client and not item._rw_client:
                    raise TypeError(
                        f"{type(owner).__name__} is a client component, so it can only render client components; "
                        f"pass {type(item).__name__} in as a child instead"
                    )
                name = type(item).__name__
                if item.key is not None:
                    segment = f"{name}#{item.key}"
                else:
                    segment = f"{name}:{counts[name]}"
                    counts[name] += 1
                out.append(await self._render_component(item, f"{owner.path}/{segment}", owner.cid))
            elif isinstance(item, Node):
                inner = scope
                if item.key is not None:
                    if not group:
                        frame.lists += 1
                        group = frame.lists
                    inner = f"{scope}{group}-{_id_part(item.key)}."
                out.append(await self._resolve_node(item, frame, counts, client, inner))
            elif isinstance(item, (TextNode, RawHTML)):
                out.append(item)
            else:
                out.extend(await self._resolve(tuple(normalize_children([item])), frame, counts, client, scope))
        return out

    def _attributes(self, node: Node) -> list[tuple[str, AttrValue]]:
        """The attributes of ``node`` as the browser gets them: with its style's class, and URLs under the root path."""
        base = self.base
        attrs: list[tuple[str, AttrValue]] = []
        classes = ""
        for name, value in node.attrs:
            if name == "class":
                classes = str(value) if value else ""
            elif base and value and value is not True and is_url_attribute(name):
                attrs.append((name, with_base(str(value), base)))
            else:
                attrs.append((name, value))
                if name in ("data-rw-menu", "data-rw-combobox"):
                    self.scripted = True  # the runtime script provides their keyboard support
        if node.style is not None and node.style:
            classes = f"{classes} {self.sheet.use(node.style)}".lstrip()
        if classes:
            attrs.insert(0, ("class", classes))
        return attrs

    async def _resolve_node(
        self, node: Node, frame: Frame, counts: Counter[str], client: bool = False, scope: str = ""
    ) -> Node:
        """``client``: the node belongs to a client component's own render, whose handlers run in the browser."""
        attrs = self._attributes(node)
        if not client:  # a client component's handlers are attached by the browser when it takes over
            for event, handler in node.events:
                hid = self._register(frame, handler, event, scope)
                attrs.append((f"data-rw-on-{event}", hid))
                if (ms := throttle_ms(handler, event)) is not None:
                    attrs.append((f"data-rw-throttle-{event}", ms))
                if event == "upload":
                    self._allow_uploads(hid, node)
        for event, ops in node.client:
            payload = ops_json(ops)
            attrs.append((f"data-rw-js-{event}", payload))
            self.scripted = True  # run in the browser: no view needed
        if node.key is not None:
            attrs.append(("data-rw-key", node.key))
        children = await self._resolve(node.children, frame, counts, client and node.tag != "rw-slot", scope)
        return Node(node.tag, attrs=tuple(attrs), children=tuple(children))

    # -- handlers & dependencies -----------------------------------------------------------

    def _register(self, frame: Frame, handler: Callable[..., Any], event: str, scope: str = "") -> str:
        """Give ``handler`` its id on this page (see :mod:`rational.handlers`).

        ``scope``: the keys of the elements around it. With ``key=`` on the rows of a list, the id names the row,
        whatever the handler captured.
        """
        check_signature(handler, event)
        if event != "submit" and getattr(handler, markers.HUMAN, False):
            raise TypeError(f"@human checks a form as it is submitted: it cannot protect an on_{event} handler")
        self.interactive = True
        made = Handler(frame.component, handler, event)
        return self.handlers.add(made, _mounted(frame.component), scope, frame.handlers)

    def _allow_uploads(self, hid: str, node: Node) -> None:
        """Remember what the file input that ``hid`` handles accepts: only these handlers take uploads."""
        if self.context.app is not None and self.context.app.storage is None:
            raise RuntimeError("a file input (FileInput) needs somewhere to keep files: App(storage=LocalStorage(...))")
        rule = node.attr("data-rw-upload")
        self.upload_rules[hid] = UploadRule.from_attr(rule) if isinstance(rule, str) else UploadRule()

    def track(self, cid: str | None, cell: Cell) -> None:
        """Remember that the component ``cid`` read ``cell`` while rendering."""
        if cid is None:
            return
        self.deps.setdefault(cell, set()).add(cid)
        self.component_deps.setdefault(cid, set()).add(cell)

    def state_changed(self, cell: Cell, old: Any = None) -> None:
        """Mark the readers of ``cell`` dirty and queue its watchers; ``old`` is the value it had."""
        self.changes += 1
        if current_frame.get() is not None:
            raise RuntimeError("state must not be assigned during render(); do it in an event handler or mount()")
        self.dirty.update(self.deps.get(cell, ()))
        for watcher in self.watchers.get(cell, ()):
            self.pending_watch.setdefault(watcher, old)
        if self.tasks:
            self.push.schedule()

    def refresh(self, component: Component) -> None:
        """Draw ``component`` again on the next flush, though no ``State`` it reads has changed.

        For a handler that changed data kept outside ``State`` (a fresh database read held in a plain
        attribute, say): only ``State`` changes mark components dirty, so without this the page would
        silently keep the old picture.
        """
        if component.cid:
            self.dirty.add(component.cid)
            if self.tasks:
                self.push.schedule()

    # -- background tasks and server push ------------------------------------------------------

    def spawn(
        self,
        comp: Component,
        fn: Callable[..., Coroutine[Any, Any, Any]],
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
    ) -> asyncio.Task[None]:
        """Start ``fn`` as a background task of ``comp``; the page then keeps a stream open for its updates."""
        if not inspect.iscoroutinefunction(fn):
            raise TypeError("run_task() needs an async function")
        if self.closed:
            raise RuntimeError("the page is gone")
        cid = _mounted(comp)
        self.interactive = True
        self.wants_stream = True
        if self.served:
            self.add_action({"op": "stream"})
        return self.background.start(cid, fn, args, kwargs)

    async def report(self, exc: Exception, message: str) -> None:
        """Log an exception from this page's background work, and tell the app's error hooks."""
        app = self.context.app
        if app is None:
            log.error(message, exc_info=exc)
        else:
            await app.report_error(exc, "task", message, context=self.context)

    def batch(self, patches: list[dict[str, Any]]) -> Batch:
        """What the browser applies next: ``patches``, new CSS rules, actions and scripts to load.

        An event's reply adds the page's new revision to it; a pushed batch carries only ``seq``.
        """
        batch: Batch = {
            "v": PROTOCOL_VERSION,
            "seq": self.seq,
            "patches": patches,
            "css": self.sheet.drain(),
            "actions": self.take_actions(),
        }
        if self.sheet.take_restart():
            batch["css_reset"] = True  # "css" is every rule the page uses now: the browser drops the others
            self._styles_in_use = len(self.sheet)
        scripts = self.take_scripts(self.base)
        if scripts:
            batch["load"] = scripts
        return batch

    def _restart_styles(self) -> None:
        """Start the page's style sheet again once it holds far more classes than the page uses.

        A style built from a changing value (``Style(width=f"{n}px")``) adds a class on every change, here
        and in the browser, for as long as the page view lives. Past ``MAX_PAGE_STYLES`` (or twice what
        the page used after the last time, for a page that really uses that many) the browser is told to
        drop the rules it holds, and the whole page is sent again with the rules it uses now.
        """
        if len(self.sheet) <= max(MAX_PAGE_STYLES, 2 * self._styles_in_use):
            return
        self.sheet.restart()
        for style in self.scripts.module_styles():  # sent once per page, not gathered by rendering
            self.sheet.use(style)
        self.resend()

    def on_session_changed(self) -> None:
        """Called by the session whenever it changes (from any tab); pushes the result to our streams."""
        if self.push.subscribers:
            self.push.schedule()

    def watch_session(self) -> None:
        """With ``App(live_session=True)``, follow the session if this page renders any of its data."""
        app = self.context.app
        session = self.session
        if app is None or not app.live_session or session is None or self.closed:
            return
        if not any(cell[0] == "s" for cell in self.deps):
            return
        session.listeners.add(self)
        app.follow_sessions(session)
        if not self.wants_stream:
            self.wants_stream = True
            if self.served:
                self.add_action({"op": "stream"})

    def sync_session_revision(self) -> None:
        """Note the session's revision as seen, and follow the session if the page reads it."""
        session = self.context.peek_session()
        if session is not None:
            self.session = session
            self.session_revision = session.revision
        self.watch_session()

    def refresh_session_state(self) -> None:
        """Mark readers of session data dirty if the session changed since we last looked."""
        session = self.context.peek_session()
        if session is None or session.revision == self.session_revision:
            return
        for cell, readers in self.deps.items():
            if cell[0] == "s":
                self.dirty.update(readers)

    def _forget_render(self, cid: str) -> None:
        for hid in self.handlers.forget(cid):
            self.upload_rules.pop(hid, None)
        for cell in self.component_deps.pop(cid, ()):
            readers = self.deps.get(cell)
            if readers is not None:
                readers.discard(cid)
                if not readers:
                    del self.deps[cell]
        self.children[cid] = set()

    def _unmount(self, cid: str) -> None:
        for child in self.tree.descendants(cid):
            self._unmount_one(child)
        self._unmount_one(cid)

    def _unmount_one(self, cid: str) -> None:
        if cid not in self.components:
            return
        self._forget_render(cid)
        self.handlers.unmounted(cid)
        comp = self.tree.remove(cid)
        assert comp is not None
        self.rendered.pop(cid, None)
        self.dirty.discard(cid)
        for cell, watcher in self.component_watches.pop(cid, ()):
            del self.watchers[cell][watcher]
            if not self.watchers[cell]:
                del self.watchers[cell]
        self.background.cancel_owned_by(cid)
        try:
            comp.unmount()
        except Exception:
            log.exception("error in %s.unmount", type(comp).__name__)
        finally:
            comp._rw_runtime = None

    # -- events ------------------------------------------------------------------------------

    async def dispatch(self, handler_id: str, payload: dict[str, Any], *, limited: bool = False) -> None:
        """Run the handler that had the id ``handler_id`` with the event's ``payload``, under the app's limits.

        The page may have been drawn again since the event was sent: ``StaleHandlerError`` if that handler is gone.
        ``limited``: the handler's ``@limit`` was counted already (an upload is, before its body is read).
        """
        found = self.handlers.find(handler_id)
        if found is None or (entry := self.handlers.get(found)) is None:
            raise StaleHandlerError
        handler, event = entry.call, entry.event
        if event == "upload" and not isinstance(payload.get("value"), UploadedFile):
            raise StaleHandlerError  # a browser event describing a file nobody uploaded: perhaps somebody else's
        app = self.context.app
        if app is not None:
            if not limited:
                await app.limiter.check(handler, self.context)
            if event == "submit":  # whatever was sent: a forged event without a form must not skip the check
                form = payload.get("form")
                payload = {**payload, "form": dict(form) if isinstance(form, dict) else {}}
                await check_submit(handler, self.context, payload["form"], self.id)
        if event == "submit":
            self._check_choices(entry.component, found, payload.get("form"))
        args = tuple(bind_payload(handler, event, payload))
        await (invoke(handler, args) if app is None else app.invoke(handler, args))

    def _check_choices(self, component: Component, handler_id: str, sent: Any) -> None:
        """Raise ``FieldError`` if the form sent a choice that the page did not show."""
        drawn = self.rendered.get(_mounted(component))
        form = find_form(drawn, handler_id) if drawn is not None else None
        if form is not None and isinstance(sent, dict):
            check_choices(self._assemble(form), sent)

    async def flush(self) -> list[dict[str, Any]]:
        """Rerender dirty components (outermost first) into morph patches."""
        await self.run_watchers()
        self.refresh_session_state()
        self._restart_styles()
        patches: list[dict[str, Any]] = []
        for _ in range(MAX_FLUSH_PASSES):
            if not self.dirty:
                break
            dirty, self.dirty = self.dirty, set()
            roots = [c for c in dirty if c in self.components and not self.tree.has_ancestor_in(c, dirty)]
            roots.sort(key=lambda c: (self.components[c].path or "").count("/"))
            for cid in roots:
                comp = self.components.get(cid)
                if comp is None:
                    continue
                try:
                    patch = await self._patch(comp)
                except PASS_THROUGH:
                    raise
                except Exception as exc:
                    boundary = self._boundary_above(cid)
                    if boundary is None:
                        raise
                    # A component inside a boundary failed as it rendered again: the boundary shows its
                    # fallback, and the patch is the boundary's.
                    patch = await self._patch(boundary, failed=exc)
                if patch is not None:
                    patches.append(patch)
        self.sync_session_revision()
        self.resync = False
        return patches

    async def _patch(self, comp: Component, failed: Exception | None = None) -> dict[str, Any] | None:
        """Render ``comp`` again and describe the change for the browser; ``None`` if nothing changed.

        ``failed``: ``comp`` is an error boundary whose child raised that, so it renders its fallback.
        """
        cid = _mounted(comp)
        old = self._shown(cid)
        if failed is not None:
            log.error("%s caught an error; it shows its fallback", type(comp).__name__, exc_info=failed)
            comp.caught(failed)  # type: ignore[attr-defined]
            await self._report(comp, failed)
        node = await self.rerender(comp)
        fine = self.context.app is not None and self.context.app.fine_patches and not self.resync
        edits = diff(old, node) if old is not None and fine else None
        if edits is None:
            return {"op": "morph", "id": cid, "html": to_html(node)}
        return {"op": "edit", "id": cid, "edits": edits} if edits else None

    def _boundary_above(self, cid: str) -> Component | None:
        """The nearest error boundary above ``cid`` that still shows its children."""
        above = self.parent.get(cid)
        while above is not None:
            comp = self.components.get(above)
            if comp is not None and getattr(comp, "_rw_catches", False) and not getattr(comp, "failed", False):
                return comp
            above = self.parent.get(above)
        return None

    async def _report(self, boundary: Component, error: Exception) -> None:
        if (on_error := getattr(boundary, "on_error", None)) is not None:
            try:
                await maybe_await(on_error(error))
            except Exception:
                log.exception("error in %s.on_error", type(boundary).__name__)

    def resend(self) -> None:
        """The browser is out of sync with this page: the next flush sends all of it."""
        self.dirty.add(self.page.cid or "")
        self.resync = True

    def add_action(self, action: dict[str, Any]) -> None:
        """Queue ``action`` (navigate, focus, open a stream...) for the browser's next batch."""
        self.actions.append(action)
        if self.tasks:  # from a background task there may be no other batch to go with
            self.push.schedule()

    def take_actions(self) -> list[dict[str, Any]]:
        """The queued actions, once each."""
        actions, self.actions = self.actions, []
        return actions

    def dispose(self) -> None:
        """Unmount everything (the page view expired or was evicted)."""
        if self.closed:
            return
        self.closed = True
        if self.session is not None:
            self.session.listeners.discard(self)
            self.session.pages.pop(self.id, None)
        for cid in list(self.components):
            self._unmount_one(cid)
        self.background.cancel_all()
        self.push.publish(None)  # closes any open streams

    def dispose_when_free(self) -> None:
        """Eviction path (synchronous, from the page store): never unmount under a running handler.

        If an event or push holds ``lock``, disposal waits for it; otherwise it runs now. Safe on a
        single event loop: the check and the call are one synchronous block, so no handler can start
        in between.
        """
        if not self.lock.locked():
            self.dispose()
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.dispose()
            return
        self.push.keep(loop.create_task(self._dispose_locked()))

    async def _dispose_locked(self) -> None:
        async with self.lock:
            self.dispose()


def _id_part(key: str) -> str:
    """``key`` as one part of a handler id, whose parts end in dots."""
    return key if key.isalnum() else quote(key, safe=" ").replace(".", "%2E").replace("~", "%7E")


def _warn_about_rows(comp: Component, lists: list[list[Handler]]) -> None:
    """In ``--dev``, name the lists whose rows changed though nothing says which handler is whose."""
    for handlers in lists:
        fn = handlers[0].call
        name = getattr(fn, "__qualname__", type(fn).__qualname__)
        if (type(comp), name) in _warned_rows:
            continue
        _warned_rows.add((type(comp), name))
        log.warning(
            "%s: the on_%s handlers of a list (%s) are told apart only by their order, and the list changed. A click "
            "on its way at that moment reaches another row. Give each row key=, or let the handler capture the "
            "row's id.",
            type(comp).__name__,
            handlers[0].event,
            name,
        )


def _mounted(comp: Component) -> str:
    """The component's id on this page; it has one from the moment it is mounted."""
    if comp.cid is None:
        raise RuntimeError(f"{type(comp).__name__} is not mounted on this page")
    return comp.cid


def _island_json(comp: Component, values: dict[str, Any], what: str) -> str:
    data = {k: v for k, v in values.items() if not callable(v)}  # callbacks reach the browser from a parent island
    try:
        return json.dumps(data, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as e:
        raise TypeError(f"{type(comp).__name__}: a client component's {what} must be JSON data ({e})") from None
