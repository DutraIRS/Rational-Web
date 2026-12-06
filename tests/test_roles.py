"""Roles and permissions: ``auth=role(...)``, ``@requires`` and the checks inside code, on every entry point."""

import enum

import pytest
from starlette.requests import Request
from starlette.testclient import TestClient as StarletteClient
from starlette.websockets import WebSocketDisconnect

from rational import (
    App,
    Button,
    Column,
    Component,
    Context,
    Forbidden,
    Page,
    Router,
    Socket,
    Text,
    Unauthorized,
    permission,
    requires,
    role,
)
from rational.access import needs
from rational.backend import Service, remote
from rational.client import ClientComponent
from rational.protocol import _server_sent_events, _still_allowed
from rational.state import State
from rational.testing import TestClient

SECRET = "r" * 40
ORIGIN = {"origin": "http://testserver"}


class World:
    """An app where the people and their roles live in a dict, as in a database."""

    def __init__(self):
        self.people = {"ada": {"admin"}, "bob": set(), "cy": {"support"}}
        self.ran = []
        self.app = App(secret_key=SECRET)
        self.sign_in()
        self.pages()
        self.service()
        self.board()
        self.socket()

    def sign_in(self):
        app = self.app

        @app.authenticate
        def who(ctx):  # the session holds only an id; the person is looked up on every request
            session = ctx.peek_session()
            name = session.user if session is not None else None
            return name if name in self.people else None

        @app.roles(permissions={"admin": ["users.delete", "users.read"], "support": ["users.read"]})
        def roles_of(name):
            return self.people[name]

        @app.page("/login/{name}")
        class Login(Page):
            name: str

            def mount(self):
                self.context.session.login(self.name)

            def render(self):
                return Text("signed in")

    def pages(self):
        app, ran = self.app, self.ran

        @app.page("/admin", auth=role("admin"))
        class Admin(Page):
            def mount(self):
                ran.append("admin mounted")

            def purge(self):
                ran.append("purge")

            def render(self):
                return Column(Text("the admin secret"), Button("Purge", on_click=self.purge))

        @app.page("/reports", auth=permission("users.read"))
        class Reports(Page):
            def render(self):
                return Text("the report")

        @app.page("/both", auth=(role("admin"), permission("users.delete")))
        class Both(Page):
            def render(self):
                return Text("needs both")

    def service(self):
        app, ran = self.app, self.ran

        @app.service
        class UserService(Service):
            @remote(auth=role("admin"))
            async def purge(self) -> dict:
                ran.append("remote purge")
                return {"purged": True}

            @remote(auth=permission("users.delete"))
            async def delete(self) -> dict:
                ran.append("remote delete")
                return {"deleted": True}

            @remote(auth="required")
            async def whoami(self) -> dict:
                return {"name": self.user}

        self.UserService = UserService

    def board(self):
        app, ran = self.app, self.ran

        class Danger(Component):
            @requires(role("admin"))
            async def wipe(self):
                ran.append("wipe")

            async def tidy(self):  # public, and it calls what is guarded
                await self.wipe()

            def render(self):
                return Column(
                    Button("Wipe", on_click=self.wipe),
                    Button("Wipe by lambda", on_click=lambda: self.wipe()),  # noqa: PLW0108 - the lambda is the point
                    Button("Tidy", on_click=self.tidy),
                )

        @app.page("/board")
        class Board(Page):
            def render(self):
                return Danger()

    def socket(self):
        class AdminChat(Socket):
            auth = role("admin")

            async def receive(self, message) -> None:
                await self.send({"echo": message})

        self.app.socket("/ws/admin")(AdminChat)

    def client(self, name=None):
        client = TestClient(self.app)
        client.csrf = ""  # what an API call must send: the session's token, once there is a session
        if name is not None:
            client.http.get(f"/login/{name}")
            client.csrf = client.open("/board").manifest["csrf"]
        return client


@pytest.fixture
def world():
    return World()


def event(client, page, handler):
    response = client.http.post(
        "/_rational/event",
        json={"v": 1, "page": page.manifest["page"], "rev": page.manifest["rev"], "handler": handler, "payload": {}},
        headers={"X-RW-CSRF": page.manifest["csrf"]},
    )
    page.manifest["rev"] = response.json().get("rev", page.manifest["rev"])
    return response


def api(client, path, *, body=None, headers=None):
    return client.http.post(
        path, json=body or {}, headers={"x-rw-csrf": getattr(client, "csrf", ""), **(headers or {})}
    )


# -- declarations -----------------------------------------------------------------------------------


def test_what_auth_asks_for():
    assert [n.kind for n in needs("required")] == ["signed_in"]
    assert needs(role("a", "b"))[0].names == ("a", "b")
    assert [n.kind for n in needs((role("a"), permission("p"), "required"))] == ["role", "permission", "signed_in"]
    assert needs(None) == ()


@pytest.mark.parametrize("bad", ["admin", "Required", "", ("admin",), ()])
def test_an_unknown_auth_text_fails_where_it_is_declared_not_by_leaving_the_door_open(bad):
    app = App()

    class Public(Page):
        def render(self):
            return Text("x")

    with pytest.raises((ValueError, TypeError)):
        app.page("/x", auth=bad)(Public)
    with pytest.raises((ValueError, TypeError)):
        remote(auth=bad)

    class Mine(Socket):
        auth = bad

    with pytest.raises((ValueError, TypeError)):
        app.socket("/ws")(Mine)
    with pytest.raises((ValueError, TypeError)):
        requires(bad)


def test_names_must_be_text_and_present():
    with pytest.raises(ValueError, match="at least one"):
        role()
    with pytest.raises(TypeError, match="text"):
        permission(7)
    with pytest.raises(TypeError, match="text"):
        role("")
    with pytest.raises(TypeError, match="not the text"):
        App().roles(permissions={"admin": "users.delete"})  # its letters would each be a permission


def test_requires_wants_an_async_method():
    with pytest.raises(TypeError, match="async def"):

        class Bad(Component):
            @requires(role("admin"))
            def wipe(self):
                pass


# -- where roles come from --------------------------------------------------------------------------


class Level(enum.Enum):
    admin = "admin"


@pytest.mark.parametrize(
    ("returned", "expected"),
    [
        ({"a", "b"}, {"a", "b"}),
        (["a"], {"a"}),
        ("administrator", {"administrator"}),  # one role: never its letters, never a substring match
        (Level.admin, {"admin"}),
        ([Level.admin], {"admin"}),
        (None, set()),
    ],
)
async def test_whatever_the_hook_returns_becomes_a_set_of_role_names(returned, expected):
    app = App(secret_key=SECRET)
    app.roles(lambda user: returned)
    ctx = Context(app)
    ctx.set_user("someone")
    assert await ctx.roles() == frozenset(expected)


async def test_a_role_that_is_a_longer_or_shorter_name_grants_nothing():
    app = App(secret_key=SECRET)
    app.roles(lambda user: "administrator")
    ctx = Context(app)
    ctx.set_user("someone")
    assert not await ctx.has_role("admin")
    assert await ctx.has_role("administrator")
    assert not await ctx.has_role("ADMINISTRATOR")


async def test_the_hook_may_be_async_and_roles_must_be_text():
    app = App(secret_key=SECRET)

    @app.roles
    async def roles_of(user):
        return [1]

    ctx = Context(app)
    ctx.set_user("someone")
    with pytest.raises(TypeError, match="roles are text"):
        await ctx.roles()


async def test_without_a_hook_a_role_check_fails_loudly_not_quietly_for_everyone():
    app = App(secret_key=SECRET)
    ctx = Context(app)
    ctx.set_user("someone")
    with pytest.raises(RuntimeError, match=r"@app\.roles"):
        await ctx.has_role("admin")
    assert await Context(app).roles() == frozenset()  # nobody signed in: nothing to look up


async def test_signed_out_callers_have_nothing_and_get_401_not_403():
    app = App(secret_key=SECRET)
    app.roles(lambda user: {"admin"})
    ctx = Context(app)
    assert not await ctx.has_role("admin") and not await ctx.has_permission("x")
    with pytest.raises(Unauthorized):
        await ctx.require_role("admin")
    ctx.set_user("someone")
    with pytest.raises(Forbidden):
        await ctx.require_role("editor")
    assert await ctx.require_role("editor", "admin") == "someone"


async def test_permissions_come_from_the_roles_mapping():
    app = App(secret_key=SECRET)
    app.roles(lambda user: {"support", "unknown"}, permissions={"support": ["users.read"], "admin": ["users.delete"]})
    ctx = Context(app)
    ctx.set_user("someone")
    assert await ctx.permissions() == frozenset({"users.read"})
    assert await ctx.has_permission("users.read", "users.delete")
    assert not await ctx.has_permission("users.delete")
    assert await ctx.require_permission("users.read") == "someone"


async def test_roles_are_looked_up_once_per_request_and_again_for_the_next_one():
    calls = []
    app = App(secret_key=SECRET)
    app.roles(lambda user: calls.append(user) or {"admin"})
    ctx = Context(app)
    ctx.set_user("ada")
    await ctx.has_role("admin")
    await ctx.has_permission("x")
    await ctx.has_role("editor")
    assert calls == ["ada"]
    ctx.set_user("ada")  # an authenticator running again (a socket's recheck): look again
    await ctx.has_role("admin")
    assert calls == ["ada", "ada"]


# -- pages ------------------------------------------------------------------------------------------


def test_a_page_with_a_role_is_for_that_role_only(world):
    assert world.client().open("/admin").status_code == 401  # anonymous: asked to sign in
    world.app.login_path = "/login"
    sent = world.client().http.get("/admin", follow_redirects=False)
    assert sent.status_code == 303 and sent.headers["location"] == "/login?next=/admin"

    refused = world.client("bob").http.get("/admin")
    assert refused.status_code == 403 and "Not allowed" in refused.text
    assert "secret" not in refused.text and "Purge" not in refused.text and "rw-manifest" not in refused.text
    assert world.client("ada").open("/admin").status_code == 200


def test_a_refused_page_is_never_built_or_rendered(world):
    world.client("bob").http.get("/admin")
    assert world.ran == []
    world.client("ada").open("/admin")
    assert world.ran == ["admin mounted"]


def test_permissions_and_combinations_on_pages(world):
    assert world.client("cy").open("/reports").status_code == 200  # support reads
    assert world.client("cy").http.get("/both").status_code == 403  # but needs both
    assert world.client("bob").http.get("/reports").status_code == 403
    assert world.client("ada").open("/both").status_code == 200


def test_pages_with_a_role_stay_out_of_the_sitemap_and_static_export():
    import asyncio
    import tempfile

    from rational.export import export_site

    world = World()
    with tempfile.TemporaryDirectory() as out:
        report = asyncio.run(export_site(world.app, out))
    skipped = {path for path, _ in report.skipped}
    assert {"/admin", "/reports", "/both"} <= skipped


def test_a_router_declares_roles_like_the_app():
    world = World()
    router = Router()

    @router.page("/staff", auth=role("support"))
    class Staff(Page):
        def render(self):
            return Text("staff room")

    world.app.include(router)
    assert world.client("bob").http.get("/staff").status_code == 403
    assert world.client("cy").open("/staff").status_code == 200


# -- events -----------------------------------------------------------------------------------------


def test_a_role_removed_while_the_page_is_open_stops_its_events(world):
    client = world.client("ada")
    page = client.open("/admin")
    assert event(client, page, page.find("Purge", "click").attrs["data-rw-on-click"]).status_code == 200
    assert world.ran == ["admin mounted", "purge"]

    world.people["ada"].discard("admin")  # an administrator changes it, in another request
    handler = page.find("Purge", "click").attrs["data-rw-on-click"]
    refused = event(client, page, handler)
    assert refused.status_code == 403
    assert refused.json()["error"] == {"code": "forbidden", "message": "Not allowed"}
    assert refused.json()["patches"] == [] if "patches" in refused.json() else True
    assert world.ran == ["admin mounted", "purge"]  # the handler did not run


def test_a_role_given_back_works_again_and_signing_out_asks_to_sign_in(world):
    client = world.client("ada")
    page = client.open("/admin")
    handler = page.find("Purge", "click").attrs["data-rw-on-click"]
    world.people["ada"].clear()
    assert event(client, page, handler).status_code == 403
    world.people["ada"].add("admin")
    assert event(client, page, handler).status_code == 200
    client.http.cookies.clear()
    stale = event(client, page, handler)
    assert stale.status_code == 403  # no session at all: refused before anything else


def test_a_user_without_the_role_cannot_post_an_event_to_a_guarded_handler_directly(world):
    client = world.client("bob")
    page = client.open("/board")
    handlers = {name: page.find(name, "click").attrs["data-rw-on-click"] for name in ("Wipe", "Wipe by lambda", "Tidy")}
    for name, handler in handlers.items():
        response = event(client, page, handler)
        assert response.status_code == 403, name
        assert response.json()["error"]["code"] == "forbidden"
    assert "wipe" not in world.ran  # not even through a lambda, nor through a public handler that calls it


def test_the_guarded_handler_runs_for_the_role_and_the_check_looks_at_the_role_each_time(world):
    client = world.client("ada")
    page = client.open("/board")
    wipe = page.find("Wipe", "click").attrs["data-rw-on-click"]
    assert event(client, page, wipe).status_code == 200
    world.people["ada"].clear()
    assert event(client, page, wipe).status_code == 403
    assert world.ran.count("wipe") == 1


def test_anonymous_callers_of_a_guarded_handler_get_401(world):
    client = world.client()
    page = client.open("/board")
    response = event(client, page, page.find("Wipe", "click").attrs["data-rw-on-click"])
    assert response.status_code == 401 and response.json()["error"]["code"] == "unauthorized"
    assert world.ran == []


# -- push streams -----------------------------------------------------------------------------------


def test_a_push_stream_cannot_be_opened_once_the_role_is_gone(world):
    client = world.client("ada")
    page = client.open("/admin")
    page_id = page.manifest["page"]
    world.people["ada"].clear()
    response = client.http.get(f"/_rational/stream?page={page_id}")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden" and "secret" not in response.text


def _request(app, sid):
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/_rational/stream",
            "headers": [(b"cookie", f"rw_sid={sid}".encode())],
            "query_string": b"",
            "server": ("testserver", 80),
            "client": ("1.2.3.4", 1),
            "scheme": "http",
        }
    )


async def test_an_open_stream_ends_when_the_role_is_taken_away(world, monkeypatch):
    monkeypatch.setattr("rational.protocol.STREAM_KEEPALIVE_SECONDS", 0.01)
    client = world.client("ada")
    page = client.open("/admin")
    runtime = world.app.pages.get(page.manifest["page"])
    request = _request(world.app, runtime.session.id)
    assert await _still_allowed(world.app, request, runtime)

    queue = runtime.push.subscribe()
    stream = _server_sent_events(world.app, request, runtime, queue)
    assert "hello" in await stream.__anext__()
    assert (await stream.__anext__()).startswith(": keepalive")  # still allowed
    world.people["ada"].clear()
    with pytest.raises(StopAsyncIteration):
        while True:
            await stream.__anext__()
    assert not await _still_allowed(world.app, request, runtime)


# -- @remote methods --------------------------------------------------------------------------------


def test_remote_methods_over_http(world):
    anonymous, bob, cy, ada = world.client(), world.client("bob"), world.client("cy"), world.client("ada")
    assert api(anonymous, "/api/user/purge").status_code == 401
    refused = api(bob, "/api/user/purge")
    assert refused.status_code == 403 and refused.json()["error"] == {"code": "forbidden", "message": "Not allowed"}
    assert api(cy, "/api/user/delete").status_code == 403  # support may read, not delete
    assert api(bob, "/api/user/whoami").json() == {"name": "bob"}  # "required" still means just signed in
    assert world.ran == []

    assert api(ada, "/api/user/purge").json() == {"purged": True}
    assert api(ada, "/api/user/delete").json() == {"deleted": True}
    assert world.ran == ["remote purge", "remote delete"]


def test_a_role_removed_stops_remote_calls_on_the_same_session_at_once(world):
    ada = world.client("ada")
    assert api(ada, "/api/user/purge").status_code == 200
    world.people["ada"].clear()
    assert api(ada, "/api/user/purge").status_code == 403
    assert world.ran == ["remote purge"]


def test_a_remote_call_from_a_page_opened_before_the_role_went(world):
    ada = world.client("ada")
    ada.open("/admin")  # the page view is alive on the server
    world.people["ada"].clear()
    assert api(ada, "/api/user/purge").status_code == 403


def test_a_signed_in_user_without_the_role_calls_the_endpoint_directly(world):
    bob = world.client("bob")
    assert api(bob, "/api/user/purge").status_code == 403


class AdminList(ClientComponent):
    text = State("not asked")

    async def mount(self):
        try:
            await self.remote(UserServiceForClients.purge)
            self.text = "purged"
        except Exception as e:
            self.text = f"{type(e).__name__}: {e}"

    def render(self):
        return Text(self.text)


class UserServiceForClients(Service):
    @remote(auth=role("admin"))
    async def purge(self) -> dict:
        return {"purged": True}


def clients_app(who):
    app = App(secret_key=SECRET)
    app.authenticate(lambda ctx: who)
    app.roles(lambda user: {"admin"} if user == "ada" else set())
    app.service(UserServiceForClients)

    @app.page("/")
    class Home(Page):
        def render(self):
            return AdminList()

    return app


@pytest.mark.parametrize(
    ("who", "shown"),
    [("ada", "purged"), ("bob", "RemoteError: Not allowed"), (None, "RemoteError: Authentication required")],
)
def test_a_client_components_remote_call_is_checked_like_the_http_endpoint(who, shown):
    assert shown in TestClient(clients_app(who)).http.get("/").text
    # and the call the browser makes is the HTTP endpoint above, which is checked the same way
    expected = {"ada": 200, "bob": 403, None: 401}[who]
    assert api(TestClient(clients_app(who)), "/api/user-service-for-clients/purge").status_code == expected


# -- in-process calls -------------------------------------------------------------------------------


async def test_a_call_in_your_own_code_keeps_a_role_check_but_not_the_sign_in_check_of_the_door(world):
    app = world.app
    admin, other, anonymous = Context(app), Context(app), Context(app)
    admin.set_user("ada")
    other.set_user("bob")
    service = world.UserService

    assert await service(admin).purge() == {"purged": True}
    with pytest.raises(Forbidden):  # a role or permission follows the method wherever it is called
        await service(other).purge()
    with pytest.raises(Forbidden):
        await service(other).delete()
    with pytest.raises(Unauthorized):  # a job, a startup hook or a page nobody signed in to
        await service(anonymous).purge()

    # auth="required" guards the HTTP door only: an in-process call is trusted code, as it always was
    assert await service(anonymous).whoami() == {"name": None}


def test_a_page_that_calls_a_guarded_service_in_process_is_refused_for_the_wrong_user():
    world = World()

    @world.app.page("/staff-list")
    class StaffList(Page):
        async def mount(self):
            self.listed = await self.use(world.UserService).purge()

        def render(self):
            return Text("listed")

    assert world.client("bob").http.get("/staff-list").status_code == 403
    assert world.client().http.get("/staff-list").status_code == 401
    assert world.client("ada").open("/staff-list").status_code == 200


async def test_the_check_inside_code(world):
    ctx = Context(world.app)
    ctx.set_user("cy")
    assert await ctx.require_permission("users.read") == "cy"
    with pytest.raises(Forbidden):
        await ctx.require_role("admin")
    service = world.UserService(ctx)
    assert await service.require_role("support") == "cy"
    with pytest.raises(Forbidden):
        await service.require_permission("users.delete")


# -- sockets ----------------------------------------------------------------------------------------


def test_a_socket_refuses_before_accepting_for_anyone_without_the_role(world):
    for who, code in ((None, 1008), ("bob", 1008)):
        with StarletteClient(world.app) as client:
            if who:
                client.get(f"/login/{who}")
            with pytest.raises(WebSocketDisconnect) as closed, client.websocket_connect("/ws/admin", headers=ORIGIN):
                pass
            assert closed.value.code == code
    with StarletteClient(world.app) as client:
        client.get("/login/ada")
        with client.websocket_connect("/ws/admin", headers=ORIGIN) as ws:
            ws.send_json("hi")
            assert ws.receive_json() == {"echo": "hi"}


def test_a_role_removed_while_a_socket_is_open_ends_it_at_the_next_message(world):
    with StarletteClient(world.app) as client:
        client.get("/login/ada")
        with client.websocket_connect("/ws/admin", headers=ORIGIN) as ws:
            ws.send_json("one")
            assert ws.receive_json() == {"echo": "one"}
            world.people["ada"].clear()
            ws.send_json("two")
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
    assert closed.value.code == 1008


def test_a_quiet_socket_is_rechecked_and_ends_when_the_role_goes(world, monkeypatch):
    monkeypatch.setattr(Socket, "recheck_seconds", 0.01)
    with StarletteClient(world.app) as client:
        client.get("/login/ada")
        with client.websocket_connect("/ws/admin", headers=ORIGIN) as ws:
            ws.send_json("one")
            assert ws.receive_json() == {"echo": "one"}
            world.people["ada"].clear()
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
    assert closed.value.code == 1008


# -- names from the browser are never roles ---------------------------------------------------------


def test_nothing_the_browser_sends_is_read_as_a_role(world):
    bob = world.client("bob")
    tricks = {
        "params": {"role": "admin", "roles": "admin", "admin": "1"},
        "headers": {"x-role": "admin", "x-roles": "admin", "x-user-role": "admin", "authorization": "Bearer admin"},
        "cookies": {"role": "admin", "roles": "admin", "rw_role": "admin"},
    }
    for key, value in tricks["cookies"].items():
        bob.http.cookies.set(key, value)
    assert bob.http.get("/admin", params=tricks["params"], headers=tricks["headers"]).status_code == 403
    for body in ({"role": "admin"}, {"roles": ["admin"]}, {"user": {"roles": ["admin"]}}):
        sent = api(bob, "/api/user/purge", body=body, headers=tricks["headers"])
        assert sent.status_code in (403, 422)
        assert sent.status_code == 403 or "role" not in sent.text
    assert world.ran == []


def test_a_role_name_that_comes_from_input_only_asks_a_question():
    world = World()
    seen = []

    @world.app.page("/ask")
    class Ask(Page):
        async def mount(self):
            wanted = self.request.query_params.get("role", "")
            seen.append(await self.context.has_role(wanted))

        def render(self):
            return Text("asked")

    for name in ("admin", "", "*", "admin,support", "ADMIN", "support"):
        world.client("bob").open(f"/ask?role={name}")
    assert seen == [False] * 6
    seen.clear()
    world.client("cy").open("/ask?role=support")
    world.client("cy").open("/ask?role=admin")
    assert seen == [True, False]


# -- page views rebuilt on another worker -----------------------------------------------------------


def test_a_page_view_is_not_rebuilt_from_its_snapshot_once_the_role_is_gone():
    from rational import PersistentSessionStore
    from rational.stores import MemorySessionDriver

    people = {"ada": {"admin"}}
    app = App(page_snapshots=MemorySessionDriver(), session_store=PersistentSessionStore(MemorySessionDriver()))
    app.authenticate(lambda ctx: ctx.peek_session().user if ctx.peek_session() else None)
    app.roles(lambda user: people[user])

    @app.page("/login")
    class Login(Page):
        def mount(self):
            self.context.session.login("ada")

        def render(self):
            return Text("in")

    @app.page("/admin", auth=role("admin"))
    class Admin(Page):
        def render(self):
            return Button("Act", on_click=lambda: None)

    client = TestClient(app)
    client.http.get("/login")
    view = client.open("/admin")
    app.pages.pop(view.manifest["page"])  # this worker no longer holds it; another one rebuilds it
    people["ada"].clear()
    reply = view.click("Act", check=False)
    assert reply["error"]["code"] == "expired"
    assert "Act" not in str(reply.get("patches"))
