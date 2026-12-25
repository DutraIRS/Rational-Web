"""Background tasks and the server-sent-events stream.

The stream never ends on its own, and the in-process test client buffers whole responses, so these
tests drive the ASGI app directly on the test's event loop.
"""

import asyncio
import json
import re

import pytest

from rational import App, Button, Column, Component, Limits, Page, State, Text, h, redirect, watch
from rational.endpoints import websocket_endpoint
from rational.testing import TestClient


class Raw:
    def __init__(self, app):
        self.app = app
        self.cookie = ""

    def _scope(self, method, path, query, headers):
        merged = {"accept": "text/html", "host": "testserver", **headers}
        if self.cookie:
            merged["cookie"] = self.cookie
        return {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "root_path": "",
            "query_string": query.encode(),
            "headers": [(k.lower().encode(), v.encode()) for k, v in merged.items()],
            "client": ("127.0.0.1", 1),
            "server": ("testserver", 80),
        }

    async def request(self, method, path, *, query="", headers=None, body=b""):
        sent = [{"type": "http.request", "body": body, "more_body": False}]
        out = []

        async def receive():
            if sent:
                return sent.pop(0)
            await asyncio.Event().wait()  # the request has no more body: wait until cancelled
            return None

        async def send(message):
            out.append(message)

        await self.app(self._scope(method, path, query, headers or {}), receive, send)
        start = next(m for m in out if m["type"] == "http.response.start")
        for name, value in start["headers"]:
            if name == b"set-cookie":
                self.cookie = value.decode().split(";", 1)[0]
        content = b"".join(m.get("body", b"") for m in out if m["type"] == "http.response.body")
        return start["status"], content

    async def open_page(self, path="/"):
        status, body = await self.request("GET", path)
        assert status == 200
        html = body.decode()
        manifest = json.loads(re.search(r'id="rw-manifest">(.*?)</script>', html, re.DOTALL).group(1))
        return manifest, html

    async def event(self, manifest, handler):
        payload = {"v": manifest["v"], "page": manifest["page"], "rev": manifest["rev"], "handler": handler}
        status, body = await self.request(
            "POST",
            manifest["endpoint"],
            headers={"content-type": "application/json", "x-rw-csrf": manifest["csrf"]},
            body=json.dumps(payload).encode(),
        )
        data = json.loads(body)
        manifest["rev"] = data.get("rev", manifest["rev"])
        return status, data

    def stream(self, manifest):
        return Stream(self, manifest)


class Stream:
    def __init__(self, raw, manifest):
        self.chunks: asyncio.Queue = asyncio.Queue()
        self.status = None
        self._buffer = ""
        self._gone = asyncio.Event()
        scope = raw._scope("GET", manifest["stream"], f"page={manifest['page']}", {"accept": "text/event-stream"})

        async def receive():
            await self._gone.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                self.status = message["status"]
            elif message["type"] == "http.response.body":
                await self.chunks.put(message.get("body", b"").decode())
                if not message.get("more_body"):
                    await self.chunks.put(None)

        self.task = asyncio.get_running_loop().create_task(raw.app(scope, receive, send))

    async def next(self, timeout=2):
        """The next ``data:`` frame, parsed; ``None`` once the stream has ended."""
        while "\n\n" not in self._buffer:
            chunk = await asyncio.wait_for(self.chunks.get(), timeout)
            if chunk is None:
                return None
            self._buffer += chunk
        frame, self._buffer = self._buffer.split("\n\n", 1)
        if not frame.startswith("data: "):
            return await self.next(timeout)
        return json.loads(frame[6:])

    async def until(self, text, timeout=2):
        while True:
            frame = await self.next(timeout)
            assert frame is not None, f"stream ended before {text!r}"
            if any(text in json.dumps(p) for p in frame.get("patches", [])):
                return frame

    async def close(self):
        self._gone.set()
        try:
            await asyncio.wait_for(self.task, 2)
        except (asyncio.CancelledError, TimeoutError):
            self.task.cancel()


def make_app():
    app = App()
    spawned = {}

    class Ticker(Component):
        count = State(0)

        async def mount(self):
            spawned["task"] = self.run_task(self.tick, 3)

        async def tick(self, times):
            for _ in range(times):
                await asyncio.sleep(0.02)
                self.count += 1

        def render(self):
            return Text(f"Count: {self.count}")

    @app.page("/")
    class Home(Page):
        def render(self):
            return Ticker()

    return app, spawned


async def test_a_background_task_can_send_the_browser_elsewhere_without_changing_state():
    app = App()

    @app.page("/")
    class Home(Page):
        async def mount(self):
            self.run_task(self.go)

        async def go(self):
            await asyncio.sleep(0.05)
            self.navigate("/there")

        def render(self):
            return Text("home")

    raw = Raw(app)
    manifest, _html = await raw.open_page()
    stream = raw.stream(manifest)
    assert await stream.next() == {"hello": 0}
    batch = await stream.next()
    assert {"op": "navigate", "url": "/there"} in batch["actions"]
    await stream.close()


async def test_background_task_pushes_patches_over_the_stream():
    app, _ = make_app()
    raw = Raw(app)
    manifest, _html = await raw.open_page()
    assert manifest["stream"] == "/_rational/stream"

    stream = raw.stream(manifest)
    hello = await stream.next()
    assert hello == {"hello": 0}

    batch = await stream.until("Count: 3")
    assert batch["seq"] > 0
    assert batch["patches"][0]["op"] == "edit"
    await stream.close()


async def test_changes_made_before_the_stream_connects_are_delivered_on_connect():
    app, spawned = make_app()
    raw = Raw(app)
    manifest, _html = await raw.open_page()
    await spawned["task"]

    stream = raw.stream(manifest)
    assert (await stream.next()) == {"hello": 0}
    await stream.until("Count: 3")
    await stream.close()


async def test_disposing_the_page_cancels_tasks_and_ends_streams():
    app, spawned = make_app()
    raw = Raw(app)
    manifest, _html = await raw.open_page()
    stream = raw.stream(manifest)
    await stream.next()

    app.pages.get(manifest["page"]).dispose()

    assert await stream.next() is None
    await asyncio.sleep(0)
    assert spawned["task"].cancelled() or spawned["task"].done()
    await stream.close()


async def test_task_started_by_an_event_tells_the_browser_to_open_the_stream():
    app = App()

    class Starter(Component):
        done = State(False)

        async def work(self):
            await asyncio.sleep(0.02)
            self.done = True

        def start(self):
            self.run_task(self.work)

        def render(self):
            return Column(Text(f"Done: {self.done}"), Button("Start", on_click=self.start))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Starter()

    raw = Raw(app)
    manifest, html = await raw.open_page()
    assert manifest["stream"] is None
    handler = re.search(r'data-rw-on-click="([^"]+)"', html).group(1)

    status, data = await raw.event(manifest, handler)
    assert status == 200
    assert {"op": "stream"} in data["actions"]

    manifest["stream"] = "/_rational/stream"
    stream = raw.stream(manifest)
    await stream.next()
    await stream.until("Done: True")
    await stream.close()


async def test_stream_requires_the_owning_session_and_a_live_page():
    app, _ = make_app()
    raw = Raw(app)
    manifest, _html = await raw.open_page()

    stranger = Raw(app)
    status, _ = await stranger.request("GET", "/_rational/stream", query=f"page={manifest['page']}")
    assert status == 403
    status, _ = await raw.request("GET", "/_rational/stream", query="page=nope")
    assert status == 410


async def test_stream_count_is_capped_per_page():
    app, _ = make_app()
    raw = Raw(app)
    manifest, _html = await raw.open_page()
    streams = [raw.stream(manifest) for _ in range(4)]
    for s in streams:
        assert await s.next() == {"hello": 0}

    extra = raw.stream(manifest)
    await asyncio.wait_for(extra.task, 2)
    assert extra.status == 429
    for s in streams:
        await s.close()


def test_run_task_rejects_sync_functions():
    app = App()

    class Bad(Component):
        def mount(self):
            self.run_task(lambda: None)

        def render(self):
            return Text("x")

    @app.page("/")
    class Home(Page):
        def render(self):
            return Bad()

    with pytest.raises(TypeError, match="async"):
        TestClient(
            app,
        ).open("/")


class Socket:
    """A raw ASGI WebSocket client."""

    def __init__(self, raw, manifest, *, origin="http://testserver", page=None, left=False):
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.accepted = False
        self.close_code = None
        self._gone = asyncio.Event()
        headers = {"origin": origin} if origin else {}
        scope = raw._scope("GET", manifest["ws"], f"page={page or manifest['page']}", headers)
        scope.update(type="websocket", scheme="ws", subprotocols=[])
        scope["headers"] = [h for h in scope["headers"] if h[0] != b"accept"]
        sent = [{"type": "websocket.connect"}]

        async def receive():
            if sent:
                return sent.pop(0)
            await self._gone.wait()
            return {"type": "websocket.disconnect", "code": 1000}

        async def send(message):
            if left:
                raise OSError("the browser has gone")
            if message["type"] == "websocket.accept":
                self.accepted = True
            elif message["type"] == "websocket.send":
                await self.inbox.put(json.loads(message["text"]))
            elif message["type"] == "websocket.close":
                self.close_code = message.get("code", 1000)
                await self.inbox.put(None)

        self.task = asyncio.get_running_loop().create_task(raw.app(scope, receive, send))

    async def next(self, timeout=2):
        return await asyncio.wait_for(self.inbox.get(), timeout)

    async def close(self):
        self._gone.set()
        await asyncio.wait_for(self.task, 2)


def make_ws_app():
    app, spawned = make_app()
    app.websocket = True
    app.fastapi.add_api_websocket_route("/_rational/ws", websocket_endpoint(app))
    return app, spawned


async def test_websocket_carries_pushed_patches():
    app, _ = make_ws_app()
    raw = Raw(app)
    manifest, _html = await raw.open_page()
    assert manifest["ws"] == "/_rational/ws"

    sock = Socket(raw, manifest)
    assert await sock.next() == {"hello": 0}
    while True:
        frame = await sock.next()
        if "Count: 3" in json.dumps(frame["patches"]):
            break
    await sock.close()
    assert not app.pages.get(manifest["page"]).push.subscribers


@pytest.mark.parametrize("known", [True, False])
async def test_a_browser_that_leaves_while_its_websocket_is_let_in(known):
    """The server cannot answer it any more: no error in the log, and no subscription that stays behind."""
    app, _ = make_ws_app()
    raw = Raw(app)
    manifest, _html = await raw.open_page()
    sock = Socket(raw, manifest, page=None if known else "gone", left=True)
    await asyncio.wait_for(sock.task, 5)
    assert not app.pages.get(manifest["page"]).push.subscribers


async def test_websocket_rejects_foreign_origin_stranger_and_missing_page():
    app, _ = make_ws_app()
    raw = Raw(app)
    manifest, _html = await raw.open_page()

    for sock in (
        Socket(raw, manifest, origin="http://evil.example"),
        Socket(raw, manifest, origin=""),
        Socket(Raw(app), manifest),
        Socket(raw, manifest, page="nope"),
    ):
        assert await sock.next() is None
        assert not sock.accepted and sock.close_code == 1008
        await sock.close()


@pytest.mark.parametrize("transport", ["sse", "websocket"])
async def test_a_stream_moves_a_first_time_visitors_page_view_to_the_main_pool(transport):
    """Opening the stream proves the browser kept the session cookie, as a first event does (pagestore.py)."""
    app, _ = make_ws_app()
    raw = Raw(app)
    manifest, _html = await raw.open_page()  # no cookie yet: the page view waits in the first-visitor pool
    page_id = manifest["page"]
    assert app.pages._new.get(page_id) is not None and app.pages._main.get(page_id) is None

    stream = raw.stream(manifest) if transport == "sse" else Socket(raw, manifest)
    assert await stream.next() == {"hello": 0}
    assert app.pages._main.get(page_id) is not None and app.pages._new.get(page_id) is None
    await stream.close()


async def test_websocket_is_off_by_default():
    app, _ = make_app()
    raw = Raw(app)
    manifest, _html = await raw.open_page()
    assert manifest["ws"] is None


# -- what an open stream may outlive ------------------------------------------------------------------------


def make_busy_app(auth=None, **limits):
    """A page that changes many times a second, so its stream never goes quiet."""
    app = App(limits=Limits(**limits))

    @app.page("/", auth=auth)
    class Feed(Page):
        n = State(0)

        async def mount(self):
            self.run_task(self.tick)

        async def tick(self):
            while True:
                await asyncio.sleep(0.02)
                self.n += 1

        def render(self):
            return Column(Text(f"n={self.n}"), Button("x", on_click=lambda: None))

    @app.page("/login")
    class Login(Page):
        def mount(self):
            self.context.session.login("ann")

        def render(self):
            return "in"

    return app


@pytest.mark.parametrize("transport", ["sse", "websocket"])
async def test_a_busy_stream_ends_after_a_sign_out_elsewhere(transport, monkeypatch):
    monkeypatch.setattr("rational.protocol.STREAM_KEEPALIVE_SECONDS", 0.4)  # longer than it is ever quiet
    app = make_busy_app(auth="required")
    raw = Raw(app)
    app.websocket = transport == "websocket"
    await raw.request("GET", "/login")
    manifest, _html = await raw.open_page()
    if transport == "websocket":
        app.fastapi.add_api_websocket_route("/_rational/ws", websocket_endpoint(app))
    stream = raw.stream(manifest) if transport == "sse" else Socket(raw, {**manifest, "ws": "/_rational/ws"})
    assert "hello" in await stream.next()
    app.pages.values()[0].session.data.clear()  # as another worker leaves it: no user, and nothing said here
    async with asyncio.timeout(2):
        while await stream.next() is not None:
            pass
    await stream.close()


async def test_a_page_somebody_is_watching_does_not_expire(monkeypatch):
    monkeypatch.setattr("rational.protocol.STREAM_KEEPALIVE_SECONDS", 0.1)
    app = make_busy_app(page_ttl=0.3)
    raw = Raw(app)
    manifest, _html = await raw.open_page()
    stream = raw.stream(manifest)
    end = asyncio.get_running_loop().time() + 0.8
    while asyncio.get_running_loop().time() < end:
        assert await stream.next() is not None
        app.pages.sweep()
    await stream.close()


async def test_a_watcher_hears_a_background_change_that_nothing_renders():
    app = App()
    heard = []

    @app.page("/")
    class Export(Page):
        progress = State(0)

        async def mount(self):
            self.run_task(self.work)

        async def work(self):
            await asyncio.sleep(0.01)
            self.progress = 100

        @watch("progress")
        def done(self):
            heard.append(self.progress)

        def render(self):
            return Button("Working", on_click=lambda: None)

    raw = Raw(app)
    manifest, _html = await raw.open_page()
    stream = raw.stream(manifest)
    await stream.next()
    await asyncio.sleep(0.1)
    assert heard == [100]
    await stream.close()


async def test_a_redirect_from_a_pushed_render_takes_the_browser_there():
    app = App(live_session=True)
    errors = []
    app.on_error(errors.append)

    @app.page("/")
    class Private(Page):
        def render(self):
            if self.context.session.get("out"):
                raise redirect("/login")
            return Button("x", on_click=lambda: None)

    raw = Raw(app)
    manifest, _html = await raw.open_page()
    stream = raw.stream(manifest)
    await stream.next()
    app.pages.values()[0].session["out"] = True
    assert (await stream.next())["actions"] == [{"op": "navigate", "url": "/login"}]
    assert not errors
    await stream.close()


async def test_a_click_on_its_way_while_the_list_changes_acts_on_the_row_it_was_made_on():
    app = App()
    deleted, pages = [], []

    @app.page("/")
    class People(Page):
        rows = State(factory=lambda: ["bob", "carol"])

        async def mount(self):
            pages.append(self)
            self.run_task(self.idle)

        async def idle(self):
            await asyncio.sleep(60)

        def render(self):
            return Column(
                *[h("p", r, Button("Delete", on_click=lambda r=r: deleted.append(r)), key=r) for r in self.rows]
            )

    raw = Raw(app)
    manifest, html = await raw.open_page()
    stream = raw.stream(manifest)
    await stream.next()
    bobs = re.findall(r'data-rw-on-click="([^"]+)"', html)[0]
    pages[0].rows = ["alice", "bob", "carol"]  # pushed while the visitor's click on bob's button travels
    await stream.next()
    await raw.event(manifest, bobs)
    assert deleted == ["bob"]
    await stream.close()
