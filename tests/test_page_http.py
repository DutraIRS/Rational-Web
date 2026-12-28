"""Per-page HTTP control: status codes, Cache-Control and ETag/304."""

import pytest

from rational import App, Button, Component, Forbidden, NotFound, Page, State, Text
from rational.backend import Service, remote
from rational.seo import Seo
from rational.testing import TestClient


def make_app():
    app = App(secret_key="k" * 40)

    @app.page("/gone")
    class Gone(Page):
        status = 410

        def render(self):
            return Text("this page has moved on")

    @app.page("/fast")
    class Fast(Page):
        cache_control = "public, max-age=3600"

        def render(self):
            return Text("cache me")

    @app.page("/tagged")
    class Tagged(Page):
        def mount(self):
            self.etag = '"v1"'

        def render(self):
            return Text("etagged content")

    @app.page("/plain")
    class Plain(Page):
        def render(self):
            return Text("defaults")

    return app


def test_status_code_comes_from_the_page():
    client = TestClient(make_app())
    assert client.http.get("/gone").status_code == 410
    assert "moved on" in client.http.get("/gone").text


def test_cache_control_and_the_default():
    client = TestClient(make_app())
    assert client.http.get("/fast").headers["cache-control"] == "public, max-age=3600"
    assert client.http.get("/plain").headers["cache-control"] in ("no-cache", "no-store")


def test_etag_answers_304_for_a_matching_if_none_match():
    client = TestClient(make_app())
    first = client.http.get("/tagged")
    assert first.headers["etag"] == '"v1"' and first.status_code == 200

    same = client.http.get("/tagged", headers={"If-None-Match": '"v1"'})
    assert same.status_code == 304 and same.headers.get("etag") == '"v1"'

    weak = client.http.get("/tagged", headers={"If-None-Match": 'W/"v1"'})
    assert weak.status_code == 304

    other = client.http.get("/tagged", headers={"If-None-Match": '"v2"'})
    assert other.status_code == 200 and "etagged content" in other.text


def test_etag_set_in_mount_from_the_page_data():
    app = App(secret_key="k" * 40)

    @app.page("/docs/{slug}")
    class Doc(Page):
        slug: str

        def mount(self):
            self.etag = f'"{self.slug}-v3"'

        def render(self):
            return Text(self.etag)

    client = TestClient(app)
    response = client.http.get("/docs/faq")
    assert response.headers["etag"] == '"faq-v3"'
    again = client.http.get("/docs/faq", headers={"If-None-Match": '"faq-v3"'})
    assert again.status_code == 304
    assert client.http.get("/docs/other", headers={"If-None-Match": '"faq-v3"'}).status_code == 200


def test_visitor_specific_pages_are_never_shared_in_a_cache():
    from rational import Button, State

    app = App()

    @app.page("/live")
    class Live(Page):
        cache_control = "public, max-age=3600"  # ignored: this page carries a CSRF token and page id
        n = State(0)

        def bump(self):
            self.n += 1

        def render(self):
            return Button(f"n={self.n}", on_click=self.bump)

    @app.page("/greet")
    class Greet(Page):
        cache_control = "public, max-age=60"
        etag = "v2"  # unquoted: quoted when sent

        def render(self):
            self.context.session["seen"] = True  # creates a session: its cookie must not be cached
            return Text("hi")

    assert TestClient(app).http.get("/live").headers["cache-control"] == "no-store"
    greet = TestClient(app).http.get("/greet")  # a new visitor: this response starts their session
    assert greet.headers["cache-control"] == "private, no-cache" and "set-cookie" in greet.headers
    assert greet.headers["etag"] == '"v2"'


def test_the_csrf_endpoint_and_cacheable_pages_with_client_components():
    from tests.clientapp import make_app as client_app

    client = TestClient(client_app())
    assert client.http.get("/_rational/csrf").json() == {"csrf": None}  # no session, nothing to protect
    client.open("/todos")  # an interactive page starts a session
    token = client.http.get("/_rational/csrf")
    assert token.headers["cache-control"] == "no-store" and len(token.json()["csrf"]) > 20

    cached = client.http.get("/cached-todos")
    assert cached.headers["cache-control"] == "public, max-age=60" and '"csrf":null' in cached.text
    assert TestClient(client_app()).http.get("/todos").headers["cache-control"] == "no-store"


def test_duplicate_page_path_is_rejected():
    app = App()

    @app.page("/")
    class A(Page):
        def render(self):
            return None

    with pytest.raises(TypeError, match="already registered"):

        @app.page("/")
        class B(Page):
            def render(self):
                return None


def test_same_page_class_at_two_paths():
    app = App()

    @app.page("/one")
    @app.page("/two")
    class Both(Page):
        def render(self):
            return None

    assert sorted(app.routes) == ["/one", "/two"]
    with pytest.raises(ValueError, match="multiple paths"):
        app.url_for(Both)
    assert app.url_for(Both, _path="/one") == "/one"
    assert app.url_for(Both, _path="/two") == "/two"
    with TestClient(app) as client:
        assert client.open("/one").status_code == 200
        assert client.open("/two").status_code == 200


def tagged(etag='"v1"', **attrs):
    app = App(secret_key="k" * 40)

    @app.page("/")
    class Tagged(Page):
        def mount(self):
            self.etag = etag
            for name, value in attrs.items():
                setattr(self, name, value)

        def render(self):
            return Text("hello")

    return TestClient(app).http


@pytest.mark.parametrize("header", ['"a", "v1"', '"a","v1"', 'W/"v1"', '"a", W/"v1", "b"', "*"])
def test_if_none_match_lists_weak_tags_and_the_wildcard(header):
    assert tagged().get("/", headers={"If-None-Match": header}).status_code == 304


def test_if_none_match_without_our_tag_gets_the_page():
    assert tagged().get("/", headers={"If-None-Match": '"other", "v2"'}).status_code == 200


def test_only_a_page_served_as_200_answers_304():
    assert tagged(status=404).get("/", headers={"If-None-Match": '"v1"'}).status_code == 404


def test_a_304_skips_building_the_document(monkeypatch):
    def fail(**kwargs):
        raise AssertionError("the document was built for nothing")

    http = tagged()
    monkeypatch.setattr("rational.pages.render_document", fail)
    assert http.get("/", headers={"If-None-Match": '"v1"'}).status_code == 304


def test_a_page_for_one_visitor_never_answers_304_with_their_token_in_it():
    class Clicks(Component):
        def render(self):
            return Button("Go", on_click=lambda: None)

    app = App()

    @app.page("/")
    class Personal(Page):
        etag = '"v1"'

        def render(self):
            return Clicks()

    reply = TestClient(app).http.get("/", headers={"If-None-Match": '"v1"'})
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store" and "etag" not in reply.headers


class Tracked(Component):
    unmounted: list = []

    def unmount(self):
        Tracked.unmounted.append(self.path)

    def render(self):
        return Text("tracked")


def test_static_pages_and_failed_renders_unmount_what_they_mounted():
    Tracked.unmounted = []
    app = App()

    @app.page("/static")
    class Static(Page):
        def render(self):
            return Tracked()

    class Explodes(Component):
        def render(self):
            raise ValueError("no")

    @app.page("/fails")
    class Fails(Page):
        def render(self):
            return [Tracked(), Explodes()]

    client = TestClient(app)
    client.http.get("/static")
    assert len(Tracked.unmounted) == 1 and len(app.pages) == 0
    with pytest.raises(ValueError):
        client.http.get("/fails")
    assert len(Tracked.unmounted) == 2


def test_url_for_encodes_what_it_puts_in_the_path():
    app = App()

    @app.page("/users/{name}")
    class User(Page):
        name: str

        def render(self):
            return Text(f"name={self.name}")

    @app.page("/files/{where:path}")
    class File(Page):
        where: str

        def render(self):
            return Text(self.where)

    assert app.url_for(User, name="a/b c?x=1") == "/users/a%2Fb%20c%3Fx%3D1"
    assert app.url_for(File, where="docs/a b.txt") == "/files/docs/a%20b.txt"
    assert "name=é x" in TestClient(app).open(app.url_for(User, name="é x")).text


async def test_paths_from_a_generator_can_be_read_again():
    app = App()

    @app.page("/p/{slug}", paths=({"slug": s} for s in ("a", "b")))
    class P(Page):
        slug: str

        def render(self):
            return Text(self.slug)

    route = app.routes["/p/{slug}"]
    assert await route.urls() == ["/p/a", "/p/b"] == await route.urls()


def test_a_path_parameter_cannot_use_a_name_that_means_something_else_on_a_page():
    app = App()
    with pytest.raises(TypeError, match=r"rename path parameter\(s\) \['status'\]"):

        @app.page("/orders/{status}")
        class Orders(Page):
            status: str

            def render(self):
                return Text("no")


def test_a_page_seen_with_a_cookie_or_a_sign_in_is_kept_out_of_shared_caches():
    from rational import role

    app = App(secret_key="k" * 40)

    @app.page("/hello")
    class Hello(Page):  # no handlers: nothing on it says it is personal, but it greets whoever asks
        etag = "v1"

        def render(self):
            return Text(f"hello {self.request.cookies.get('name', 'stranger')}")

    @app.page("/news")
    class News(Page):
        cache_control = "public, max-age=60"

        def render(self):
            return Text("news")

    @app.page("/admin", auth=role("admin"))
    class Admin(Page):
        cache_control = "public, max-age=60"

        def render(self):
            return Text("admin")

    client = TestClient(app)
    anonymous = client.http.get("/hello")
    assert anonymous.headers["cache-control"] == "no-cache" and anonymous.headers["etag"] == '"v1"'
    # A shared cache that stored Ada's page would answer Bob's If-None-Match with it: it was "no-cache".
    ada = client.http.get("/hello", headers={"Cookie": "name=ada"})
    assert ada.headers["cache-control"] == "private, no-cache" and ada.headers["etag"] == '"v1"'
    signed = client.http.get("/hello", headers={"Authorization": "Bearer t"})
    assert signed.headers["cache-control"] == "private, no-cache"
    declared = client.http.get("/news", headers={"Cookie": "name=ada"})
    assert declared.headers["cache-control"] == "public, max-age=60"  # what the page says it is stands
    app.authenticate(lambda ctx: {"id": "ada"})
    app.roles(lambda user: {"admin"})
    admin = client.http.get("/admin")
    assert admin.status_code == 200 and admin.headers["cache-control"] == "private, no-cache"  # but not here


def test_a_remote_answer_is_not_stored_by_default():

    app = App(secret_key="k" * 40)

    @app.service
    class Me(Service):
        @remote(method="GET")
        def profile(self) -> dict:
            return {"name": "whoever asked"}

    answer = TestClient(app).http.get("/api/me/profile", headers={"Cookie": "rw_sid=x"})
    assert answer.headers.get("cache-control") == "no-store"  # it had none: a shared cache could keep it


def test_remote_answers_say_how_they_may_be_cached():

    app = App(secret_key="k" * 40)

    @app.service
    class Feed(Service):
        @remote(method="GET")
        def latest(self) -> list:
            return [1, 2]

        @remote(method="GET", cache_control="public, max-age=60")
        def popular(self) -> list:
            return [3]

        @remote(method="GET", auth="required", cache_control="public, max-age=60")
        def mine(self) -> list:
            return [4]

    app.authenticate(lambda ctx: {"id": "ada"})

    client = TestClient(app)
    assert client.http.get("/api/feed/latest").headers["cache-control"] == "no-store"  # it had none at all
    assert client.http.get("/api/feed/popular").headers["cache-control"] == "public, max-age=60"
    with_cookie = client.http.get("/api/feed/popular", headers={"Cookie": "rw_sid=x"})
    assert with_cookie.headers["cache-control"] == "public, max-age=60"  # declared: it stands
    assert client.http.get("/api/feed/mine").headers["cache-control"] == "private, no-store"  # but not with auth


def test_only_a_get_can_be_cached():
    from rational.backend import remote

    with pytest.raises(ValueError, match="GET"):
        remote(method="POST", cache_control="public, max-age=60")


# -- error pages -------------------------------------------------------------------------------------------


def test_the_apps_error_page_answers_404s_and_500s_in_its_own_layout():
    class Oops(Page):
        message: str

        def mount(self):
            self.title = f"Oops {self.status}"

        def render(self):
            return Text(f"OOPS {self.status}: {self.message}")

    app = App(error_page=Oops)

    @app.page("/gone/{slug}")
    class Gone(Page):
        slug: str

        def mount(self):
            raise NotFound  # a deleted record: a 404 from mount(), not a mistyped address

        def render(self):
            return Text("never")

    @app.page("/forbidden")
    class ForbiddenPage(Page):
        def mount(self):
            raise Forbidden

        def render(self):
            return Text("never")

    @app.page("/boom")
    class Boom(Page):
        def render(self):
            raise RuntimeError("exploded")

    client = TestClient(app)
    missing = client.http.get("/no-such-page", headers={"accept": "text/html"})
    assert missing.status_code == 404 and "OOPS 404" in missing.text
    assert "<title>Oops 404</title>" in missing.text  # the app's own document, layout and all
    gone = client.http.get("/gone/xyz")
    assert gone.status_code == 404 and "OOPS 404" in gone.text
    refused = client.http.get("/forbidden")
    assert refused.status_code == 403 and "OOPS 403" in refused.text
    with TestClient(app, raise_server_exceptions=False) as failing:
        answer = failing.http.get("/boom", headers={"accept": "text/html"})
    assert answer.status_code == 500 and "OOPS 500" in answer.text


def test_a_broken_error_page_falls_back_to_the_fixed_one():
    class Broken(Page):
        message: str

        def render(self):
            raise RuntimeError("the error page is broken too")

    app = App(error_page=Broken)
    response = TestClient(app).http.get("/no-such-page", headers={"accept": "text/html"})
    assert response.status_code == 404 and "Page not found" in response.text


def test_an_error_page_must_be_a_page_with_a_message():
    with pytest.raises(TypeError, match="Page subclass"):
        App(error_page=object)

    class Nope(Page):
        pass

    with pytest.raises(TypeError, match="message"):
        App(error_page=Nope)


def hsts_of(url, **settings):
    app = App(secret_key="k" * 40, api_only=True, **settings)
    return TestClient(app).http.get(url).headers.get("strict-transport-security")


def test_hsts_is_sent_over_https_and_only_when_asked_for():
    https = "https://shop.example/api/openapi.json"
    assert hsts_of(https) is None
    assert hsts_of(https, hsts=31_536_000) == "max-age=31536000"
    assert hsts_of(https.replace("https:", "http:"), hsts=31_536_000) is None
    assert hsts_of("https://shop.example/nothing-here", hsts=0) == "max-age=0"  # 0 makes browsers forget it
    everywhere = "max-age=63072000; includeSubDomains; preload"
    assert hsts_of(https, hsts=everywhere) == everywhere


@pytest.mark.parametrize(
    "hsts", [True, -1, 1.5, "", "31536000", "max-age=1 day", "includeSubDomains", "max-age=1\nX: y"]
)
def test_hsts_a_browser_would_ignore_is_refused(hsts):
    with pytest.raises(ValueError, match="hsts="):
        App(hsts=hsts)


# -- HEAD: what link checkers and uptime monitors send ------------------------------------------------------


def make_head_app():
    app = App(secret_key="k" * 40, csp=True)
    Seo(app, site_url="https://example.com")

    @app.service
    class Shop(Service):
        @remote(method="GET", cache_control="public, max-age=60")
        async def prices(self, item: int) -> list[int]:
            return [item, 2]

        @remote(method="GET", auth="required")
        async def orders(self) -> list[int]:
            return []

        @remote
        async def buy(self) -> None: ...

    @app.page("/")
    class Clicker(Page):
        tab = State("home", query="tab")
        theme = State("light", scope="session")

        def pick(self):
            self.tab = "other"

        def render(self):
            if self.tab == "gone":
                raise NotFound("No such tab")
            return Button(f"{self.tab} {self.theme}", on_click=self.pick)

    @app.page("/tagged")
    class Tagged(Page):
        etag = "v1"

        def render(self):
            return Text("etagged content")

    @app.page("/members", auth="required")
    class Members(Page):
        def render(self):
            return Text("members")

    @app.endpoint("/confirm")
    async def confirm(ctx):
        raise AssertionError("a mail scanner's HEAD must not run this")

    return app


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/?tab=gone",
        "/tagged",
        "/members",
        "/missing",
        "/sitemap.xml",
        "/robots.txt",
        "/_rational/runtime.js",
        "/api/shop/prices?item=1",
        "/api/shop/prices?item=x",
        "/api/shop/orders",
    ],
)
def test_head_answers_with_the_status_and_headers_of_get_and_no_body(path):
    client = TestClient(make_head_app())
    for headers in ({"accept": "text/html"}, {}):
        get = client.http.get(path, headers=headers, follow_redirects=False)
        client.http.cookies.clear()
        head = client.http.head(path, headers=headers, follow_redirects=False)
        assert head.status_code == get.status_code != 405
        assert head.content == b""
        wanted, got = dict(get.headers), dict(head.headers)
        length = got.pop("content-length", None)
        assert length in (None, wanted.pop("content-length"))  # it may be left out, not be wrong
        wanted.pop("set-cookie", None)
        assert got.keys() == wanted.keys()
        for each in (got, wanted):  # these two hold something random
            each.pop("content-security-policy", None)
            each.pop("x-request-id")
        assert got == wanted


def test_a_head_request_keeps_no_page_view_and_starts_no_session():
    app = make_head_app()
    client = TestClient(app)
    for _ in range(3):
        assert "set-cookie" not in client.http.head("/").headers
    assert len(app.pages) == len(app.sessions._new) == 0
    page = client.open("/")
    client.http.head("/")  # by someone who has a session: it is left as it was
    page.click("home light")
    assert len(app.pages) == len(app.sessions._store) == 1


def test_head_is_refused_where_nobody_declared_it():
    client = TestClient(make_head_app())
    refused = client.http.head("/confirm")
    assert (refused.status_code, refused.headers["allow"]) == (405, "GET")
    assert client.http.post("/confirm").headers["allow"] == "GET"
    assert client.http.head("/api/shop/buy").status_code == 405
    assert client.http.head("/_rational/stream?page=x").status_code == 405
    paths = client.http.get("/openapi.json").json().get("paths", {})
    assert not any("head" in operations for operations in paths.values())
