"""Security and robustness of the HTTP event protocol and page routing."""

import asyncio
import json
from typing import Annotated, ClassVar

import httpx
import pytest
from pydantic import Field
from starlette.websockets import WebSocketDisconnect

from rational import (
    App,
    Button,
    Column,
    Component,
    FieldError,
    Forbidden,
    Limits,
    NotFound,
    Page,
    State,
    Text,
    redirect,
)
from rational.backend import Service, remote
from rational.context import Context
from rational.endpoints import websocket_endpoint
from rational.session import hashed_id
from rational.testing import TestClient


class Counter(Component):
    count = State(0)

    def increment(self):
        self.count += 1

    def boom(self):
        raise RuntimeError("secret internals")

    def render(self):
        return Column(
            Text(f"Count: {self.count}"),
            Button("Increment", on_click=self.increment),
            Button("Boom", on_click=self.boom),
        )


@pytest.fixture
def app():
    app = App(limits=Limits(event_burst=5, event_rate=0.001))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Counter()

    @app.page("/users/{user_id}")
    class User(Page):
        user_id: int

        def mount(self):
            if self.user_id == 404:
                raise NotFound("No such user")
            if self.user_id == 0:
                raise redirect("/")

        def render(self):
            return Text(f"user #{self.user_id}")

    @app.page("/private", auth="required")
    class Private(Page):
        def render(self):
            return Text("secret")

    return app


def clicks(view, label):
    """The id of the handler that the button ``label`` runs."""
    return view.find(label, "click").attrs["data-rw-on-click"]


def post_event(client, view, handler=None, **overrides):
    handler = clicks(view, "Increment") if handler is None else handler
    body = {
        "v": 1,
        "page": view.manifest["page"],
        "rev": view.manifest["rev"],
        "handler": handler,
        "payload": {},
    }
    headers = {"X-RW-CSRF": view.manifest["csrf"]}
    headers.update(overrides.pop("headers", {}))
    body.update(overrides)
    response = client.http.post("/_rational/event", json=body, headers=headers)
    data = response.json()
    if "rev" in data:
        view.manifest["rev"] = data["rev"]
    if "csrf" in data:
        view.manifest["csrf"] = data["csrf"]
    return response


def test_event_requires_csrf_token(app):
    client = TestClient(app)
    page = client.open("/")
    response = post_event(client, page, headers={"X-RW-CSRF": "wrong"})
    assert response.status_code == 403 and response.json()["error"]["code"] == "csrf"


def test_event_requires_the_owning_session(app):
    owner = TestClient(app)
    page = owner.open("/")
    attacker = TestClient(app)
    attacker.open("/")  # has its own valid session
    response = post_event(attacker, page)
    assert response.status_code == 403
    assert "Count: 0" in owner.open("/").text


@pytest.mark.parametrize("failure", ["rational", "unexpected"])
def test_remote_errors_finalize_session_rotation(failure):
    from rational.backend import Service, remote

    app = App()

    @app.service
    class AccountService(Service):
        @remote()
        def login_then_fail(self, failure: str) -> None:
            self.context.session.login("alice")
            if failure == "rational":
                raise FieldError("email", "Already registered")
            raise RuntimeError("operation failed")

    client = TestClient(app)
    session = app.sessions.create()
    old_id = session.id

    response = client.http.post(
        "/api/account/login-then-fail",
        json={"failure": failure},
        headers={"X-RW-CSRF": session.csrf, "Cookie": f"rw_sid={old_id}"},
    )

    assert response.status_code == (422 if failure == "rational" else 500)
    new_id = response.headers["set-cookie"].split(";", 1)[0].split("=", 1)[1]
    assert new_id and new_id != old_id
    assert app.sessions.get(old_id) is None
    assert app.sessions.get(new_id).user == "alice"


def test_failed_page_render_finalizes_rotated_session():
    app = App()

    @app.page("/")
    class Broken(Page):
        def render(self):
            self.context.session.login("alice")
            raise RuntimeError("render failed")

    client = TestClient(app)
    client.http.__init__(client.app, raise_server_exceptions=False)

    response = client.http.get("/")

    assert response.status_code == 500
    new_id = response.headers["set-cookie"].split(";", 1)[0].split("=", 1)[1]
    session = app.sessions.get(new_id)
    assert session is not None and session.user == "alice"


def test_unknown_page_session_is_gone(app):
    client = TestClient(app)
    page = client.open("/")
    response = post_event(client, page, page="nope")
    assert response.status_code == 410


def test_event_revision_prevents_duplicate_mutations(app):
    client = TestClient(app)
    page = client.open("/")
    original_revision = page.manifest["rev"]
    page.click("Increment")
    request = {"v": 1, "page": page.manifest["page"], "rev": original_revision, "payload": {}}
    request["handler"] = clicks(page, "Increment")
    headers = {"X-RW-CSRF": page.manifest["csrf"]}

    replay = client.http.post("/_rational/event", json=request, headers=headers)

    assert replay.status_code == 409
    assert replay.json()["error"]["code"] == "stale_revision"
    assert replay.json()["actions"] == [{"op": "reload"}]
    assert "Count: 1" in page.text


def test_testing_client_accepts_stale_revision_responses(app):
    page = TestClient(app).open("/")
    original_revision = page.manifest["rev"]
    page.click("Increment")
    page.manifest["rev"] = original_revision

    replay = page.fire(clicks(page, "Increment"), {})

    assert replay["error"]["code"] == "stale_revision"
    assert "Count: 1" in page.text


@pytest.mark.asyncio
async def test_session_state_mutations_are_serialized_across_page_views():
    app = App()

    class SharedCounter(Component):
        count = State(0, scope="session")

        async def increment(self):
            current = self.count
            await asyncio.sleep(0.02)
            self.count = current + 1

        def render(self):
            return Button(f"Count: {self.count}", on_click=self.increment)

    @app.page("/")
    class Home(Page):
        def render(self):
            return SharedCounter()

    client = TestClient(app)
    first_page = client.open("/")
    second_page = client.open("/")

    cookie_header = "; ".join(f"{name}={value}" for name, value in client.http.cookies.items())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        responses = await asyncio.gather(
            *(
                http.post(
                    page.manifest["endpoint"],
                    json={
                        "v": page.manifest["v"],
                        "page": page.manifest["page"],
                        "rev": page.manifest["rev"],
                        "handler": page.find("Count:", "click").get("data-rw-on-click"),
                        "payload": {},
                    },
                    headers={"X-RW-CSRF": page.manifest["csrf"], "Cookie": cookie_header},
                )
                for page in (first_page, second_page)
            )
        )

    assert [response.status_code for response in responses] == [200, 200]
    assert "Count: 2" in client.open("/").text


def test_protocol_version_mismatch(app):
    client = TestClient(app)
    page = client.open("/")
    assert post_event(client, page, v=99).status_code == 410


def test_malformed_and_oversized_events(app):
    client = TestClient(app)
    client.open("/")
    assert client.http.post("/_rational/event", content=b"{not json").status_code == 400
    assert client.http.post("/_rational/event", content=b"x" * 70_000).status_code == 413


@pytest.mark.parametrize(
    "forged",
    [
        lambda real: "increment",
        lambda real: "__init__",
        lambda real: "c1.1",
        lambda real: "c1.99~",
        lambda real: "",
        lambda real: "~",
        lambda real: ".",
        lambda real: real.replace("c1.", "c0.", 1),
        lambda real: "c1." + "a" * 7 + ".1~",
    ],
)
def test_handler_ids_cannot_reach_arbitrary_methods(app, forged):
    client = TestClient(app)
    page = client.open("/")
    data = post_event(client, page, handler=forged(clicks(page, "Increment"))).json()
    assert data["error"]["code"] == "stale"
    assert "Count: 0" in page.text


def test_internal_errors_are_not_leaked(app):
    client = TestClient(app)
    page = client.open("/")
    response = post_event(client, page, handler=clicks(page, "Boom"))
    assert response.status_code == 500
    assert "secret" not in response.text and response.json()["error"]["code"] == "internal"


def test_rate_limit(app):
    client = TestClient(app)
    page = client.open("/")
    statuses = [post_event(client, page).status_code for _ in range(7)]
    assert statuses[:5] == [200] * 5 and statuses[5:] == [429, 429]


def test_typed_path_params(app):
    client = TestClient(app)
    assert "user #7" in client.open("/users/7").text
    assert client.open("/users/abc").status_code == 404
    page = client.open("/users/404")
    assert page.status_code == 404 and "No such user" in page.text
    response = client.http.get("/users/0", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/"


def test_path_params_keep_their_annotated_constraints():
    app = App()

    @app.page("/items/{item_id}")
    class Item(Page):
        item_id: Annotated[int, Field(ge=1)]

        def render(self):
            return Text(f"item {self.item_id}")

    client = TestClient(app)
    assert "item 5" in client.open("/items/5").text
    assert client.open("/items/0").status_code == 404
    assert client.open("/items/-3").status_code == 404


def test_path_params_stay_typed_when_another_annotation_exists_only_for_type_checkers():
    app = App()

    @app.page("/items/{item_id}")
    class Item(Page):
        item_id: int
        price: ClassVar["Decimal | None"] = None  # noqa: F821 - imported under `if TYPE_CHECKING:`, say

        def render(self):
            return Text(f"{type(self.item_id).__name__} {self.item_id}")

    client = TestClient(app)
    assert "int 7" in client.open("/items/7").text
    assert client.open("/items/abc").status_code == 404

    with pytest.raises(TypeError, match="item_id: the type of this path parameter cannot be resolved"):

        @app.page("/other/{item_id}")
        class Other(Page):
            item_id: "ItemId"  # noqa: F821

            def render(self):
                return Text("x")


def test_remote_parameters_keep_their_annotated_constraints():
    class Feed(Service):
        @remote(method="GET")
        def recent(self, limit: Annotated[int, Field(ge=1, le=100)] = 20) -> dict:
            return {"limit": limit}

        @remote
        def rename(self, name: Annotated[str, Field(min_length=1, max_length=20)]) -> dict:
            return {"name": name}

    app = App()
    app.service(Feed)
    client = TestClient(app)
    assert client.http.get("/api/feed/recent?limit=50").json() == {"limit": 50}
    assert client.http.get("/api/feed/recent?limit=100000").status_code == 422
    assert client.http.get("/api/feed/recent?limit=0").status_code == 422
    assert client.http.post("/api/feed/rename", json={"name": "Ada"}).json() == {"name": "Ada"}
    assert client.http.post("/api/feed/rename", json={"name": ""}).status_code == 422
    assert client.http.post("/api/feed/rename", json={"name": "x" * 21}).status_code == 422


def test_auth_required_pages(app):
    assert TestClient(app).open("/private").status_code == 401
    app.login_path = "/login"
    response = TestClient(app).http.get("/private", follow_redirects=False)
    assert response.headers["location"] == "/login?next=/private"


def test_html_404_and_json_404(app):
    client = TestClient(app)
    assert "Page not found" in client.open("/missing").text
    assert client.http.get("/missing", headers={"accept": "application/json"}).json() == {"detail": "Not Found"}


def test_static_pages_have_no_session_cookie_or_runtime():
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Text("static")

    response = TestClient(app).http.get("/")
    assert "set-cookie" not in response.headers
    assert "runtime.js" not in response.text and "rw-manifest" not in response.text


def test_session_cookie_flags_and_security_headers(app):
    response = TestClient(app).http.get("/")
    cookie = response.headers["set-cookie"]
    assert "rw_sid=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


def test_csp_nonce_mode():
    app = App(csp=True)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Text("x")

    response = TestClient(app).http.get("/")
    policy = response.headers["content-security-policy"]
    nonce = policy.split("'nonce-")[1].split("'")[0]
    assert f'<style id="rw-styles" nonce="{nonce}">' in response.text
    assert "script-src 'self';" in policy


def test_assets_are_served_with_long_cache(app):
    client = TestClient(app)
    runtime = client.http.get(app.runtime_src)
    theme = client.http.get(app.theme_href)
    assert runtime.status_code == theme.status_code == 200
    assert "immutable" in runtime.headers["cache-control"]
    assert "--rw-color-primary" in theme.text
    assert runtime.headers["x-content-type-options"] == "nosniff"
    assert theme.headers["referrer-policy"] == "strict-origin-when-cross-origin"


def test_api_responses_have_baseline_security_headers(app):
    response = TestClient(app).http.get("/api/openapi.json")

    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "SAMEORIGIN"


def test_manifest_cannot_break_out_of_script():
    from rational.document import json_for_script

    assert "</script>" not in json_for_script({"x": "</script><script>alert(1)</script>"})


def test_a_session_holds_a_bounded_number_of_pages():
    app = App(limits=Limits(pages_per_session=2))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Counter()

    client = TestClient(app)
    first = client.open("/")
    client.open("/")
    client.open("/")
    assert post_event(client, first).status_code == 410


def test_mounted_under_a_sub_path():
    from fastapi import FastAPI

    from rational.backend import Service, remote

    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Counter()

    @app.service
    class PingService(Service):
        @remote(method="GET")
        def ping(self) -> str:
            return "pong"

    outer = FastAPI()
    outer.mount("/app", app)
    client = TestClient(outer)
    page = client.open("/app/")
    assert page.manifest["endpoint"] == "/app/_rational/event" and page.manifest["base"] == "/app"
    assert f'src="/app{app.runtime_src}"' in page.html and f'href="/app{app.theme_href}"' in page.html
    assert client.http.get(f"/app{app.runtime_src}").status_code == 200
    page.click("Increment")
    assert "Count: 1" in page.text
    assert client.http.get("/app/api/ping/ping").json() == "pong"


def test_the_apps_own_links_carry_the_sub_path():
    from fastapi import FastAPI

    from rational import Button, State, h

    app = App(favicon="/static/icon.svg")

    class Links(Component):
        section = State("about")

        def render(self):
            return h(
                "nav",
                h("a", "Section", href=f"/{self.section}"),
                h("a", "Already", href="/app/kept"),
                h("a", "Other site", href="https://example.org/x"),
                h("a", "Same host", href="//cdn.example.org/y"),
                h("a", "Relative", href="next"),
                h("a", "Top", href="#top"),
                h("img", src="/static/logo.svg", alt=""),
                Button("Change", on_click=self.change),
            )

        def change(self):
            self.section = "contact"

    @app.page("/")
    class Home(Page):
        def render(self):
            return Links()

    outer = FastAPI()
    outer.mount("/app", app)
    page = TestClient(outer).open("/app/")
    html = page.html
    assert 'href="/app/about"' in html and 'src="/app/static/logo.svg"' in html
    assert 'rel="icon" href="/app/static/icon.svg"' in html
    for unchanged in (
        'href="/app/kept"',
        'href="https://example.org/x"',
        'href="//cdn.example.org/y"',
        'href="next"',
        'href="#top"',
    ):
        assert unchanged in html
    data = page.click("Change")
    assert "/app/contact" in json.dumps(data["patches"]) and '"/contact"' not in json.dumps(data["patches"])
    assert 'href="/"' not in TestClient(outer).http.get("/app/missing", headers={"accept": "text/html"}).text


def test_routers_compose_pages_services_and_hooks():
    from rational import Router
    from rational.backend import Service, remote

    started = []
    admin = Router(prefix="/admin/")

    @admin.page("/")
    class AdminHome(Page):
        def render(self):
            return Text("admin home")

    @admin.page("/users/{user_id}")
    class AdminUser(Page):
        user_id: int

        def render(self):
            return Text(f"user {self.user_id}")

    @admin.service
    class StatsService(Service):
        @remote(method="GET")
        def count(self) -> int:
            return 3

    admin.on_startup(lambda: started.append(True))
    site = Router()
    site.include(admin)

    app = App()
    app.include(site)
    with TestClient(app) as client:
        assert "admin home" in client.open("/admin").text
        assert "user 7" in client.open("/admin/users/7").text
        assert client.http.get("/api/stats/count").json() == 3
    assert started == [True]
    assert app.url_for(AdminUser, user_id=5) == "/admin/users/5"


def session_stores():
    from rational import PersistentSessionStore
    from rational.stores import MemorySessionDriver

    return [None, PersistentSessionStore(MemorySessionDriver())]


@pytest.mark.parametrize("store", session_stores(), ids=["memory", "persistent"])
def test_login_in_an_event_rotates_the_session_and_its_csrf_token(store):
    app = App(session_store=store)

    class Login(Component):
        def sign_in(self):
            self.context.session.login("ada")

        def render(self):
            return Column(Text(f"user: {self.context.user}"), Button("Sign in", on_click=self.sign_in))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Login()

    client = TestClient(app)
    page = client.open("/")
    old_csrf = page.manifest["csrf"]
    page.click("Sign in")

    session = app.sessions.get(client.http.cookies["rw_sid"])
    assert session is not None and session.user == "ada"
    assert page.manifest["csrf"] == session.csrf != old_csrf  # the next event must be accepted
    page.click("Sign in")
    assert "user: ada" in page.text


@pytest.mark.parametrize("store", session_stores(), ids=["memory", "persistent"])
def test_a_failed_request_rotates_before_anything_is_stored(store):
    from rational.backend import Service, remote

    app = App(session_store=store)

    @app.service
    class AccountService(Service):
        @remote()
        def login_then_fail(self) -> None:
            self.context.session.login("alice")
            raise RuntimeError("operation failed")

    client = TestClient(app)
    client.http.__init__(client.app, raise_server_exceptions=False)
    session = app.sessions.create()
    old_id = session.id

    response = client.http.post(
        "/api/account/login-then-fail",
        json={},
        headers={"X-RW-CSRF": session.csrf, "Cookie": f"rw_sid={old_id}"},
    )

    assert response.status_code == 500
    new_id = response.headers["set-cookie"].split(";", 1)[0].split("=", 1)[1]
    assert new_id != old_id and app.sessions.get(old_id) is None
    if store is not None:
        records = store.driver._items
        assert f"rational:session:{hashed_id(old_id)}" not in records  # the login was never stored under the old id
        assert '"rw.user":"alice"' in records[f"rational:session:{hashed_id(new_id)}"][1].decode()


@pytest.mark.parametrize(
    "target",
    ["https://evil.example", "//evil.example", "/\\evil.example", "/\t/evil.example", "/\n/evil.example", "", None],
)
def test_local_path_refuses_other_sites(target):
    from rational import local_path

    assert local_path(target) == "/"
    assert local_path(target, default="/home") == "/home"


@pytest.mark.parametrize("target", ["/", "/orders", "/orders?page=2&sort=new", "/a/b#c", "/caf%C3%A9"])
def test_local_path_keeps_paths_on_this_site(target):
    from rational import local_path

    assert local_path(target) == target


def test_redirects_cannot_run_script():
    from rational.errors import Redirect

    for url in ("javascript:alert(1)", " JAVASCRIPT:alert(1)", "data:text/html,<script>"):
        with pytest.raises(ValueError):
            Redirect(url)
    assert Redirect("https://pay.example/checkout").url == "https://pay.example/checkout"


def test_login_redirect_keeps_the_query_and_encodes_it():
    app = App(login_path="/login")

    @app.page("/orders", auth="required")
    class Orders(Page):
        def render(self):
            return Text("orders")

    response = TestClient(app).http.get("/orders?page=2&sort=new", follow_redirects=False)
    assert response.headers["location"] == "/login?next=/orders%3Fpage%3D2%26sort%3Dnew"


def test_a_non_ascii_csrf_header_is_refused_not_a_crash(app):
    client = TestClient(app)
    page = client.open("/")
    response = post_event(client, page, headers={"X-RW-CSRF": "é".encode("latin-1")})
    assert response.status_code == 403


def test_starargs_handler_is_rejected():
    from rational.binding import check_signature

    with pytest.raises(TypeError, match="must not take \\*args"):
        check_signature(lambda *args: None)


def test_two_required_arguments_is_rejected():
    from rational.binding import check_signature

    with pytest.raises(TypeError, match="at most one argument"):
        check_signature(lambda a, b: None)


def test_bodies_over_the_limit_are_refused_before_reading_them():
    class Echo(Service):
        @remote
        async def ping(self, text: str) -> dict:
            return {"text": text}

    app = App(limits=Limits(max_request_bytes=1024))
    app.service(Echo)
    client = TestClient(app)
    assert client.http.post("/api/echo/ping", json={"text": "short"}).json() == {"text": "short"}

    declared = client.http.post("/api/echo/ping", json={"text": "x" * 2000})
    assert declared.status_code == 413 and declared.json()["error"]["code"] == "too_large"
    assert declared.headers["x-content-type-options"] == "nosniff"

    def chunks():
        for _ in range(4):
            yield b"x" * 512

    chunked = client.http.post("/api/echo/ping", content=chunks())  # no Content-Length: counted as it arrives
    assert chunked.status_code == 413


def test_oversized_events_are_refused_from_their_declared_length():
    app = App(limits=Limits(max_event_bytes=64))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Button("Go", on_click=lambda: None)

    client = TestClient(app)
    client.open("/")
    reply = client.http.post("/_rational/event", content=b"x" * 65)
    assert reply.status_code == 413 and reply.json()["error"]["code"] == "too_large"


def signed_in_page_app():
    app = App(login_path="/login")
    runs = []

    @app.page("/login")
    class Login(Page):
        def mount(self):
            self.context.session.login("ada")

        def render(self):
            return Text("signed in")

    @app.page("/account", auth="required")
    class Account(Page):
        def act(self):
            runs.append("acted")

        def sign_out(self):
            self.context.session.logout()

        def render(self):
            return Column(Button("Act", on_click=self.act), Button("Sign out", on_click=self.sign_out))

    return app, runs


def test_a_signed_out_visitor_cannot_use_a_page_that_requires_signing_in():
    app, runs = signed_in_page_app()
    client = TestClient(app)
    client.http.get("/login")
    page = client.open("/account")
    page.click("Act")
    assert runs == ["acted"]

    runtime = app.pages.get(page.manifest["page"])
    runtime.session.data.clear()  # signed out elsewhere, say
    reply = page.click("Act", check=False)
    assert reply["error"]["code"] == "stale_revision" and {"op": "reload"} in reply["actions"]
    assert runs == ["acted"]


def test_streams_of_such_a_page_refuse_a_signed_out_visitor():
    app, _runs = signed_in_page_app()
    client = TestClient(app)
    client.http.get("/login")
    page = client.open("/account")
    app.pages.get(page.manifest["page"]).session.data.clear()
    assert client.http.get(f"/_rational/stream?page={page.manifest['page']}").status_code == 403


def test_websocket_streams_of_such_a_page_refuse_a_signed_out_visitor():
    app, _runs = signed_in_page_app()
    app.websocket = True
    app.fastapi.add_api_websocket_route("/_rational/ws", websocket_endpoint(app))
    client = TestClient(app)
    client.http.get("/login")
    page = client.open("/account")
    app.pages.get(page.manifest["page"]).session.data.clear()
    with (
        pytest.raises(WebSocketDisconnect),
        client.http.websocket_connect(
            f"/_rational/ws?page={page.manifest['page']}", headers={"origin": "http://testserver"}
        ),
    ):
        pass


class Flaky(Component):
    mode = State("")

    def render(self):
        if self.mode == "crash":
            raise ValueError("render exploded")
        if self.mode == "redirect":
            raise redirect("/elsewhere")
        if self.mode == "forbidden":
            raise Forbidden("Not for you")
        return Column(
            Text(f"mode={self.mode}"),
            *[
                Button(m, on_click=lambda m=m: setattr(self, "mode", m))
                for m in ("ok", "crash", "redirect", "forbidden")
            ],
        )


def flaky_app(**kwargs):
    app = App(**kwargs)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Flaky()

    return app


def test_a_render_that_fails_after_an_event_answers_like_any_failed_event_and_the_page_recovers():
    crashes = []

    class Once(Component):
        armed = State(False)

        def arm(self):
            self.armed = True

        def render(self):
            if self.armed and not crashes:
                crashes.append(True)
                raise ValueError("render exploded")
            return Column(Text(f"armed={self.armed}"), Button("Arm", on_click=self.arm))

    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Once()

    page = TestClient(app).open("/")
    reply = page.click("Arm", check=False)
    assert reply["error"] == {"code": "internal", "message": "Something went wrong"} and reply["patches"] == []

    page.click("Arm")  # the handler is gone, so the browser is out of step: it gets the whole page again
    assert "armed=True" in page.text


def test_a_redirect_or_refusal_from_a_re_render_reaches_the_browser():
    page = TestClient(flaky_app()).open("/")
    assert page.click("redirect", check=False)["actions"] == [{"op": "navigate", "url": "/elsewhere"}]
    page = TestClient(flaky_app()).open("/")
    reply = page.click("forbidden", check=False)
    assert reply["error"]["code"] == "forbidden"


def test_debug_mode_explains_a_failed_re_render():
    page = TestClient(flaky_app(debug=True)).open("/")
    assert "render exploded" in page.click("crash", check=False)["error"]["message"]


def _own_cookie_app():
    """An app that signs people in with its own signed cookie, not the framework session (review #2)."""
    app = App(secret_key="x" * 40)
    deleted = []

    @app.authenticate
    def who(ctx: Context):
        return ctx.cookies.get("me", signed=True)

    @app.service
    class Account(Service):
        @remote(auth="required")
        async def delete(self) -> dict:
            deleted.append(self.user)
            return {"deleted": True}

    @app.service
    class Public(Service):
        @remote
        async def ping(self) -> dict:
            return {"pong": True}

    client = TestClient(app)
    client.http.cookies.set("me", app.signer("rational.cookie:me").sign("ada"))
    return app, client, deleted


def test_remote_calls_with_cookies_but_no_session_need_the_csrf_header():
    _app, client, deleted = _own_cookie_app()
    assert client.http.get("/api/public/ping").status_code == 405  # sanity: the routes are POSTs

    forged = client.http.post("/api/account/delete", json={})  # cookies, but no header
    assert forged.status_code == 403 and forged.json()["error"]["code"] == "csrf"
    assert deleted == []

    headers = {"x-rw-csrf": "", "content-type": "text/plain"}
    as_text = client.http.post("/api/account/delete", content=b"{}", headers=headers)
    assert as_text.status_code in (415, 422) and deleted == []  # 422: newer FastAPI refuses it first

    sent = client.http.post("/api/account/delete", json={}, headers={"x-rw-csrf": ""})  # what rational.call sends
    assert sent.status_code == 200 and deleted == ["ada"]


def test_remote_calls_without_cookies_need_no_csrf_header():
    app, _, _ = _own_cookie_app()
    assert TestClient(app).http.post("/api/public/ping", json={}).json() == {"pong": True}
