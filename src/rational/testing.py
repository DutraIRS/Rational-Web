"""Test pages without a browser.

    client = TestClient(app)
    page = client.open("/")
    page.click("Increment")
    assert "Count: 1" in page.text

Events go through the real HTTP endpoint (cookies, CSRF, validation); patches
are applied to a lightweight DOM so later lookups see the updated page.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any, Self

from starlette.testclient import TestClient as _StarletteClient

from .rendering.html import VOID_TAGS

if TYPE_CHECKING:
    from .app import App


class El:
    """An element of the lightweight DOM of a test page: its ``tag``, ``attrs``, ``parent`` and ``children``."""

    def __init__(self, tag: str, attrs: dict[str, str], parent: El | None = None) -> None:
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list[El | str] = []

    @property
    def text(self) -> str:
        """The element's text with whitespace collapsed, leaving out ``script``, ``style`` and ``title``."""
        parts = [
            c if isinstance(c, str) else c.text
            for c in self.children
            if isinstance(c, str) or c.tag not in ("script", "style", "title")
        ]
        return " ".join(" ".join(parts).split())

    def iter(self) -> Iterator[El]:
        """Every element below this one, in document order."""
        for child in self.children:
            if isinstance(child, El):
                yield child
                yield from child.iter()

    def find_all(self, tag: str | None = None, **attrs: str) -> list[El]:
        """The elements below this one with this tag (any if ``None``) and attributes; ``_`` in a name is ``-``."""
        out = []
        for el in self.iter():
            if tag is not None and el.tag != tag:
                continue
            if all(el.attrs.get(k.replace("_", "-")) == v for k, v in attrs.items()):
                out.append(el)
        return out

    def get(self, name: str) -> str | None:
        """The value of the attribute ``name``, or ``None`` if it is not set."""
        return self.attrs.get(name)

    def __repr__(self) -> str:
        return f"<{self.tag} {self.attrs}>"


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = El("#root", {})
        self.current = self.root

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        el = El(tag, {k: "" if v is None else v for k, v in attrs}, self.current)
        self.current.children.append(el)
        if tag not in VOID_TAGS:
            self.current = el

    def handle_endtag(self, tag: str) -> None:
        node: El | None = self.current
        while node is not None and node.tag != tag:
            node = node.parent
        if node is not None and node.parent is not None:
            self.current = node.parent

    def handle_data(self, data: str) -> None:
        self.current.children.append(data)


def parse(html: str) -> El:
    """Parse HTML into a tree of ``El`` and return its root."""
    parser = _Parser()
    parser.feed(html)
    parser.close()
    return parser.root


def _hidden_and_ticked(form: El) -> dict[str, Any]:
    """What a browser sends for the form's hidden fields and checkboxes: nothing for a box that is not ticked,
    and a list for several boxes of one name."""
    fields: dict[str, Any] = {}
    boxes: dict[str, list[El]] = {}
    for field in form.find_all("input"):
        name = field.get("name")
        if not name or "disabled" in field.attrs:
            continue
        if field.get("type") == "hidden":
            fields[name] = field.get("value") or ""
        elif field.get("type") == "checkbox":
            boxes.setdefault(name, []).append(field)
    for name, group in boxes.items():
        ticked = [box.attrs.get("value", "on") for box in group if "checked" in box.attrs]
        if len(group) > 1:
            fields[name] = ticked
        elif ticked:
            fields[name] = ticked[0]
    return fields


class EventFailedError(AssertionError):
    """The server refused an event or an upload, or the page cannot take events."""


class PageView:
    """A page opened by ``TestClient.open``: its DOM, and the events a visitor can send to it."""

    def __init__(self, client: TestClient, path: str, response: Any) -> None:
        self.client = client
        self.path = path
        self.status_code: int = response.status_code
        self.dom = parse(response.text)
        manifest = self.dom.find_all("script", id="rw-manifest")
        self.manifest: dict[str, Any] | None = json.loads(manifest[0].text) if manifest else None
        if self.manifest is not None and "page" not in self.manifest:
            self.manifest = None  # navigation-only manifest: no events can be sent
        self.last: dict[str, Any] = {}

    @property
    def text(self) -> str:
        """The visible text of the page's body."""
        body = self.dom.find_all("body")
        return (body[0] if body else self.dom).text

    @property
    def html(self) -> str:
        """The page's HTML as it is now, with the patches applied."""
        return _serialize(self.dom)

    # -- finding -----------------------------------------------------------------------------

    def find(self, text: str, event: str) -> El:
        """The element handling ``event`` whose accessible name (``aria-label``, else its text) contains
        ``text``; the closest match wins."""
        attr = f"data-rw-on-{event}"
        named = [(el, el.get("aria-label") or el.text) for el in self.dom.iter() if attr in el.attrs]
        matches = [(el, name) for el, name in named if text in name]
        if not matches:
            raise LookupError(f"no element with {attr} named {text!r}")
        best: El = min(matches, key=lambda pair: len(pair[1]))[0]
        return best

    def field(self, label: str) -> El:
        """The form control labelled ``label``.

        Raises ``LookupError`` if there is none.
        """
        for lab in self.dom.find_all("label"):
            if label in lab.text and lab.get("for"):
                found = self.dom.find_all(id=lab.get("for") or "")
                if found:
                    return found[0]
        raise LookupError(f"no form control labelled {label!r}")

    # -- interacting ---------------------------------------------------------------------------

    def click(self, text: str, *, check: bool = True) -> dict[str, Any]:
        """Click the element named ``text`` and return the server's reply.

        A refused event raises ``EventFailedError`` unless ``check=False``.
        """
        return self.fire(self.find(text, "click").attrs["data-rw-on-click"], {}, check=check)

    def input(self, label: str, value: Any, event: str = "input") -> dict[str, Any]:
        """Send ``event`` (``input`` by default) for the control labelled ``label``, with ``value``.

        Raises ``LookupError`` if the control has no handler for it.
        """
        el = self.field(label)
        handler = el.get(f"data-rw-on-{event}")
        if handler is None:
            raise LookupError(f"control {label!r} has no on_{event} handler")
        return self.fire(handler, {"value": value})

    def submit(self, data: dict[str, Any], *, button: str | None = None, check: bool = True) -> dict[str, Any]:
        """Submit the form that has an ``on_submit`` handler, with ``data`` over its hidden fields and its
        checkboxes as the page shows them (``{"news": False}`` unticks one).

        ``button`` picks the form by its text. Raises ``LookupError`` if there is no such form.
        """
        forms = [f for f in self.dom.find_all("form") if "data-rw-on-submit" in f.attrs]
        if button is not None:
            forms = [f for f in forms if button in f.text]
        if not forms:
            raise LookupError("no form with an on_submit handler")
        shown = _hidden_and_ticked(forms[0])
        return self.fire(forms[0].attrs["data-rw-on-submit"], {"form": {**shown, **data}}, check=check)

    def fire(self, handler: str, payload: dict[str, Any], *, check: bool = True) -> dict[str, Any]:
        """Send an event for ``handler`` with ``payload`` through the real endpoint, and apply the reply's patches.

        Returns the reply. A refused event raises ``EventFailedError`` unless ``check=False``.
        """
        if self.manifest is None:
            raise EventFailedError("page is not interactive")
        response = self.client.http.post(
            self.manifest["endpoint"],
            json={
                "v": self.manifest["v"],
                "page": self.manifest["page"],
                "rev": self.manifest["rev"],
                "handler": handler,
                "payload": payload,
            },
            headers={"X-RW-CSRF": self.manifest["csrf"]},
        )
        return self._take(response, check=check)

    def upload(
        self, label: str, name: str, data: bytes, content_type: str | None = None, *, check: bool = True
    ) -> dict[str, Any]:
        """Upload ``data`` as a file called ``name`` through the file input labelled ``label``, the way the
        browser does: the handler receives an :class:`~rational.storage.UploadedFile`, and the reply's patches
        are applied. ``content_type`` is what the browser would say the file is (``None``: it says nothing).

        Raises:
            LookupError: the page has no such file input.
            EventFailedError: the upload was refused (unless ``check=False``, which returns the reply).
        """
        handler = self.field(label).get("data-rw-on-upload")
        if handler is None:
            raise LookupError(f"control {label!r} is not a file input with an on_upload handler")
        if self.manifest is None or not self.manifest.get("upload"):
            raise EventFailedError("page is not interactive, or the app has no storage")
        response = self.client.http.post(
            self.manifest["upload"],
            params={"page": self.manifest["page"], "rev": self.manifest["rev"], "handler": handler, "name": name},
            content=data,
            headers={"X-RW-CSRF": self.manifest["csrf"], **({"Content-Type": content_type} if content_type else {})},
        )
        return self._take(response, check=check)

    def _take(self, response: Any, *, check: bool) -> dict[str, Any]:
        if self.manifest is None:
            raise EventFailedError("page is not interactive")
        data: dict[str, Any] = response.json()
        self.last = data
        self.manifest["rev"] = data.get("rev", self.manifest["rev"])
        if data.get("csrf"):
            self.manifest["csrf"] = data["csrf"]
        for patch in data.get("patches", []):
            self._apply(patch)
        if (
            check
            and "error" in data
            and data["error"]["code"]
            not in (
                "validation_error",
                "stale",
                "stale_revision",
            )
        ):
            raise EventFailedError(f"{response.status_code}: {data['error']}")
        return data

    def _apply(self, patch: dict[str, Any]) -> None:
        targets = self.dom.find_all(data_rw_c=patch["id"])
        if not targets:
            return
        old = targets[0]
        if patch["op"] == "edit":
            for kind, path, tag, arg in patch["edits"]:
                el = old
                for i in path:
                    el = [c for c in el.children if isinstance(c, El)][i]
                assert el.tag == tag, f"edit expected <{tag}> but found <{el.tag}>"
                if kind == "a":
                    for name, value in arg.items():
                        if value is None:
                            el.attrs.pop(name, None)
                        else:
                            el.attrs[name] = value
                elif kind == "t":
                    el.children = [arg] if arg else []
                else:
                    self._replace(el, arg)
            return
        self._replace(old, patch["html"])

    @staticmethod
    def _replace(old: El, html: str) -> None:
        new = parse(html).children[0]
        assert isinstance(new, El) and old.parent is not None
        index = old.parent.children.index(old)
        new.parent = old.parent
        old.parent.children[index] = new


class TestClient:
    """Opens the pages of an app in this process, without a browser. Works as a context manager."""

    __test__ = False  # not a pytest test class

    def __init__(self, app: App, *, address: str | None = None, raise_server_exceptions: bool = True) -> None:
        """``address``: the IP address the requests come from, to test what is limited per address.

        ``raise_server_exceptions=False``: a page that fails answers its 500 response instead of the
        test seeing its exception, so the error page, its status and its headers can be checked.
        """
        self.app = app
        target = app if address is None else _from_address(app, address)
        self.http = _StarletteClient(target, raise_server_exceptions=raise_server_exceptions)

    def __enter__(self) -> Self:
        self.http.__enter__()
        return self

    def __exit__(self, *exc: object) -> None:
        self.http.__exit__(*exc)

    def open(self, path: str) -> PageView:
        """Request ``path`` as a browser would, and return it as a ``PageView``."""
        return PageView(self, path, self.http.get(path, headers={"accept": "text/html"}))


def _from_address(app: App, address: str) -> Any:
    """``app`` as the ASGI application it is, with every connection coming from ``address``."""

    async def asgi(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if "client" in scope:  # a request or a WebSocket; not the lifespan
            scope = {**scope, "client": (address, 50000)}
        await app(scope, receive, send)

    return asgi


def _serialize(el: El) -> str:
    from .rendering.html import escape_attr, escape_text

    parts: list[str] = []
    for child in el.children:
        if isinstance(child, str):
            parts.append(escape_text(child))
            continue
        attrs = "".join(f' {k}="{escape_attr(v)}"' for k, v in child.attrs.items())
        parts.append(f"<{child.tag}{attrs}>")
        if child.tag not in VOID_TAGS:
            parts.append(_serialize(child) + f"</{child.tag}>")
    return "".join(parts)
