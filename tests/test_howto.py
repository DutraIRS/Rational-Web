"""The guides run as printed: every file under ``docs/howto/code`` works as its page says."""

import asyncio
import importlib.util
import os
import re
import sys
from pathlib import Path

import pytest

from rational.mail import Memory
from rational.testing import TestClient

CODE = Path(__file__).resolve().parent.parent / "docs" / "howto" / "code"
HTML = {"accept": "text/html"}


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"howto_{name}", CODE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def routing():
    return load("routing")


@pytest.fixture
def signin(monkeypatch):
    monkeypatch.setenv("RATIONAL_SECRET_KEY", "a-secret-for-the-sign-in-guide-0123456789")
    module = load("signin")
    module.mailer.backend = Memory()
    return module


@pytest.fixture
def uploads(monkeypatch, tmp_path):
    monkeypatch.setenv("RATIONAL_SECRET_KEY", "a-secret-for-the-uploads-guide-0123456789")
    module = load("uploads")
    module.storage.directory = tmp_path / "uploads"
    return module


@pytest.fixture
def events():
    return load("events")


def get(client: TestClient, path: str):
    return client.http.get(path, headers=HTML, follow_redirects=False)


# -- routing ----------------------------------------------------------------------------------------------


def test_path_parameters_are_typed_and_checked(routing):
    with TestClient(routing.app) as client:
        assert "This is Ada" in get(client, "/people/1").text
        assert get(client, "/people/abc").status_code == 404  # not an int
        assert get(client, "/people/0").status_code == 404  # breaks ge=1
        missing = get(client, "/people/9")  # NotFound raised by the page
        assert missing.status_code == 404 and "Nobody has that number" in missing.text
        assert "docs/guide/setup.txt" in get(client, "/files/docs/guide/setup.txt").text  # {where:path}
        assert get(client, "/news/latest").status_code == 200
        assert "Page not found" in get(client, "/golf/latest").text  # matched, failed the enum: the framework's 404


def test_fixed_paths_go_before_the_parameter_routes_that_match_them(routing):
    from rational import App, Page, Text

    app = App()

    @app.page("/people/{person_id}")
    class Person(Page):
        person_id: int

        def render(self):
            return Text("person")

    @app.page("/people/new")
    class NewPerson(Page):
        def render(self):
            return Text("form")

    with TestClient(app) as client:
        assert get(client, "/people/new").status_code == 404  # the first route took it and failed int
        assert get(client, "/about/").status_code == 404
    with TestClient(routing.app) as client:
        assert "A form for a new person" in get(client, "/people/new").text


def test_routers_nest_and_the_catch_all_designs_the_404_page(routing):
    with TestClient(routing.app) as client:
        assert "Help, version 1" in get(client, "/help/v1").text
        assert "Help about start" in get(client, "/help/v1/start").text
        missing = get(client, "/x/y/z")
        assert missing.status_code == 404 and "There is nothing at /x/y/z" in missing.text
        assert routing.app.url_for(routing.Person, person_id=1) == "/people/1"
        assert routing.app.url_for(routing.FilePage, where="a b/c") == "/files/a%20b/c"


def test_redirects(routing):
    with TestClient(routing.app) as client:
        old = get(client, "/old-about")
        assert (old.status_code, old.headers["location"]) == (301, "/about")
        moved = get(client, "/go-home")
        assert (moved.status_code, moved.headers["location"]) == (303, "/")
        members = get(client, "/members?x=1")
        assert members.status_code == 303 and members.headers["location"] == "/login?next=/members%3Fx%3D1"


def test_login_follows_next_only_to_paths_on_this_site(routing):
    with TestClient(routing.app) as client:
        assert client.open("/login?next=/members").click("Sign in")["actions"] == [
            {"op": "navigate", "url": "/members"}
        ]
        evil = client.open("/login?next=https://evil.example").click("Sign in")
        assert evil["actions"] == [{"op": "navigate", "url": "/"}]


def test_state_kept_in_the_query(routing):
    with TestClient(routing.app) as client:
        page = client.open("/search?q=tea&page=2")
        assert "Results for 'tea', page 2" in page.text
        assert "page 1" in client.open("/search?page=x").text  # a value that does not convert is ignored
        assert {"op": "query", "name": "page", "value": "3"} in page.click("Next page")["actions"]
        assert {"op": "query", "name": "q", "value": "milk"} in page.input("Search", "milk")["actions"]


async def test_export_paths_list_the_pages_to_write(routing):
    route = routing.app.routes["/docs/{slug}.html"]
    assert await route.urls() == ["/docs/intro.html", "/docs/setup.html"]


# -- sign-in -----------------------------------------------------------------------------------------------

PASSWORD = "correct horse battery"


def sign_up(client: TestClient, name="Ada", email="ada@example.com"):
    return client.open("/signup").submit({"name": name, "email": email, "password": PASSWORD})


def test_sign_up_signs_in_and_the_account_page_needs_it(signin):
    with TestClient(signin.app) as client:
        anonymous = get(client, "/account")
        assert anonymous.status_code == 303 and anonymous.headers["location"] == "/login?next=/account"
        assert sign_up(client)["actions"] == [{"op": "navigate", "url": "/account"}]
        assert "Hello, Ada" in client.open("/account").text
        assert signin.USERS[1]["password"].startswith("scrypt$")  # a hash, never the password


def test_sign_up_refuses_short_passwords_and_taken_addresses(signin):
    with TestClient(signin.app) as client:
        weak = {"name": "Ada", "email": "ada@example.com", "password": "short"}
        weak = client.open("/signup").submit(weak, check=False)
        assert weak["error"]["details"][0]["field"] == "password"
        sign_up(client)
        taken = client.open("/signup").submit(
            {"name": "Eve", "email": "ada@example.com", "password": PASSWORD}, check=False
        )
        assert taken["error"]["details"] == [{"field": "email", "message": "An account with this email already exists"}]


def test_sign_in_says_the_same_for_a_wrong_password_and_an_unknown_address(signin):
    with TestClient(signin.app) as client:
        sign_up(client)
        client.http.cookies.clear()
        page = client.open("/login?next=/account")
        wrong = page.submit({"email": "ada@example.com", "password": "nope"}, check=False)
        unknown = page.submit({"email": "who@example.com", "password": "nope"}, check=False)
        assert wrong["error"]["details"] == unknown["error"]["details"]
        assert wrong["error"]["details"][0]["message"] == "Wrong email or password"
        ok = page.submit({"email": "ada@example.com", "password": PASSWORD})
        assert ok["actions"] == [{"op": "navigate", "url": "/account"}]


def test_sign_in_is_rate_limited(signin):
    with TestClient(signin.app) as client:
        page = client.open("/login")
        for _ in range(5):
            page.submit({"email": "ada@example.com", "password": "nope"}, check=False)
        sixth = page.submit({"email": "ada@example.com", "password": "nope"}, check=False)
        assert sixth["error"]["code"] == "rate_limited"


def test_sign_out_ends_the_session(signin):
    with TestClient(signin.app) as client:
        sign_up(client)
        account = client.open("/account")
        assert account.click("Sign out")["actions"] == [{"op": "navigate", "url": "/login"}]
        assert get(client, "/account").status_code == 303


def test_the_service_refuses_anonymous_callers(signin):
    with TestClient(signin.app) as client:
        csrf = client.open("/login").manifest["csrf"]
        anonymous = client.http.post("/api/account/whoami", json={}, headers={"X-RW-CSRF": csrf})
        assert anonymous.status_code == 401
        sign_up(client)
        csrf = client.open("/account").manifest["csrf"]
        signed_in = client.http.post("/api/account/whoami", json={}, headers={"X-RW-CSRF": csrf})
        assert signed_in.json()["email"] == "ada@example.com"


def test_forgotten_password_end_to_end(signin):
    with TestClient(signin.app) as client:
        sign_up(client)
        client.http.cookies.clear()
        page = client.open("/forgot-password")
        page.submit({"email": "ada@example.com"})
        assert "we sent it a link" in page.text
        client.open("/forgot-password").submit({"email": "nobody@example.com"})  # the same answer, no email
        assert len(signin.mailer.backend.outbox) == 1
        link = re.search(r"/reset-password\?token=([\w.\-]+)", signin.mailer.backend.outbox[0].text).group(1)
        reset = client.open(f"/reset-password?token={link}")
        assert reset.submit({"password": "a brand new password"})["actions"] == [{"op": "navigate", "url": "/account"}]
        again = client.open(f"/reset-password?token={link}").submit({"password": "yet another one"}, check=False)
        assert again["error"]["details"][0]["message"] == "This link has expired or was already used"
        client.http.cookies.clear()
        login = client.open("/login").submit({"email": "ada@example.com", "password": "a brand new password"})
        assert login["actions"]


def test_a_new_password_signs_out_the_intruders_browser(signin):
    with TestClient(signin.app) as owner, TestClient(signin.app) as intruder:
        sign_up(owner)
        intruder.open("/login").submit({"email": "ada@example.com", "password": PASSWORD})
        assert "Hello, Ada" in intruder.open("/account").text
        owner.open("/forgot-password").submit({"email": "ada@example.com"})
        token = re.search(r"token=([\w.\-]+)", signin.mailer.backend.outbox[-1].text).group(1)
        owner.open(f"/reset-password?token={token}").submit({"password": "a brand new password"})
        assert "Hello, Ada" in owner.open("/account").text
        assert get(intruder, "/account").status_code == 303


def test_one_account_cannot_be_guessed_at_from_many_addresses(signin):
    refused = 0
    for n in range(8):
        page = TestClient(signin.app, address=f"203.0.113.{n}").open("/login")
        for _ in range(5):
            answer = page.submit({"email": "Ada@example.com ", "password": "nope"}, check=False)
            refused += answer["error"]["code"] == "rate_limited"
    assert refused == 10  # 30 tries an hour, whoever makes them


# -- several workers ---------------------------------------------------------------------------------------


def test_the_workers_app_shares_one_store_for_everything_that_must_be_shared(monkeypatch):
    pytest.importorskip("redis")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/9")
    workers = load("workers")
    app = workers.app
    assert app.sessions.driver is workers.driver  # sessions
    assert app.resume.driver is workers.driver  # page snapshots
    assert app.limiter.driver is workers.driver  # rate limits
    assert app.bus is not None and app.live_session
    assert type(workers.jobs.store).__name__ == "RedisJobStore" and workers.jobs.app is app


# -- the proxy files ---------------------------------------------------------------------------------------


def test_the_proxy_files_keep_what_the_guide_explains():
    nginx = (CODE / "nginx.conf").read_text(encoding="utf-8")
    for needed in (
        "proxy_set_header Host $http_host",  # the WebSocket origin check compares Origin with Host
        "proxy_set_header X-Forwarded-Proto $scheme",
        "proxy_set_header X-Forwarded-For $remote_addr",
        "proxy_set_header Upgrade $http_upgrade",
        "location = /_rational/stream",
        "proxy_buffering off",
        "proxy_read_timeout 1h",
        "client_max_body_size 10m",
    ):
        assert needed in nginx
    # With "*" below the app believes the first address in the header: it must not be one the visitor wrote.
    assert "X-Forwarded-For $proxy_add" not in nginx + (CODE.parent / "proxy.rst").read_text(encoding="utf-8")
    yaml = pytest.importorskip("yaml")
    compose = yaml.safe_load((CODE / "compose.yaml").read_text(encoding="utf-8"))
    app = compose["services"]["app"]
    assert app["environment"]["FORWARDED_ALLOW_IPS"] == "*" and "ports" not in app  # only nginx reaches it
    assert compose["services"]["nginx"]["ports"] == ["80:80"]


# -- uploads ----------------------------------------------------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
PDF = b"%PDF-1.7\n" + b"x" * 200


def test_uploads_keep_a_photo_and_documents(uploads):
    with TestClient(uploads.app) as client:
        view = client.open("/")
        assert "No photo yet" in view.text
        view.upload("Profile photo", "me.png", PNG, "image/png")
        [image] = view.dom.find_all("img")
        photo = client.http.get(image.get("src"))
        assert photo.status_code == 200 and photo.content == PNG
        view.upload("Documents", "cv.pdf", PDF, "application/pdf")
        view.upload("Documents", "people.csv", b"name\n" + b"Ada\n" * 30, "application/vnd.ms-excel")  # Windows
        links = view.dom.find_all("a")
        assert [link.text for link in links] == ["cv.pdf", "people.csv"]
        assert all(client.http.get(link.get("href")).status_code == 200 for link in links)


def test_uploads_refuse_what_the_page_says_they_refuse(uploads):
    with TestClient(uploads.app) as client:
        view = client.open("/")
        empty = view.upload("Documents", "empty.pdf", b"%PDF-1.7\n", "application/pdf", check=False)
        assert empty["error"]["details"] == [{"field": "documents", "message": "This file looks empty"}]
        gif = view.upload("Profile photo", "me.gif", b"GIF89a" + b"\x00" * 50, "image/gif", check=False)
        assert gif["error"]["code"] == "unsupported_type"
        big = view.upload("Profile photo", "big.png", PNG + b"\x00" * 2_000_000, "image/png", check=False)
        assert big["error"]["code"] == "too_large"
        folder = uploads.storage.directory
        assert not folder.exists() or not any(folder.iterdir())  # nothing refused is kept


# -- events -----------------------------------------------------------------------------------------------


def cards_in(view, column: str) -> list[str]:
    [section] = view.dom.find_all("section", aria_label=column)
    return [card.text for card in section.find_all("li")]


def drop(view, item: str, column: str):
    target = view.find(column, "drop")  # found again each time: the page renders after every drop
    return view.fire(target.get("data-rw-on-drop"), {"data": {"x": 0, "y": 0, "item": item}})


def test_events_a_card_dropped_on_a_column_moves_there(events):
    with TestClient(events.app) as client:
        board = client.open("/")
        assert cards_in(board, "Done") == []
        drop(board, "docs", "Done")
        assert cards_in(board, "Done") == ["Write the docs"]
        assert cards_in(board, "To do") == ["Fix the sign-in bug"]
        drop(board, "no-such-card", "Done")  # what the browser says was dropped is checked
        assert cards_in(board, "Done") == ["Write the docs"]
        assert all(li.get("draggable") == "true" and li.get("tabindex") == "0" for li in board.dom.find_all("li"))


def test_events_the_note_says_how_much_of_it_was_read(events):
    with TestClient(events.app) as client:
        page = client.open("/")
        note = page.find("Note", "scroll")
        assert note.get("data-rw-throttle-scroll") == "250"
        sizes = {"left": 0, "content_width": 300, "view_width": 300, "content_height": 1200, "view_height": 200}
        page.fire(note.get("data-rw-on-scroll"), {"data": {"top": 500, **sizes}})
        assert "Read: 50%" in page.text
        page.fire(note.get("data-rw-on-scroll"), {"data": {"top": 1000, **sizes}})
        assert "Read: 100%" in page.text


# -- MongoDB, Kafka and GraphQL ---------------------------------------------------------------------------

MONGODB = os.environ.get("RATIONAL_TEST_MONGODB")  # such as mongodb://localhost:27017
KAFKA = os.environ.get("RATIONAL_TEST_KAFKA")  # such as localhost:9092


def test_mongodb_gets_no_query_operator_from_a_visitor():
    pytest.importorskip("pymongo")
    http = TestClient(load("mongo").app).http  # not started, and no server is asked
    assert http.get("/api/guestbook/by", params={"name[$ne]": ""}).status_code == 422
    refused = http.request("GET", "/api/guestbook/by", json={"name": {"$ne": ""}})
    assert refused.status_code == 422


@pytest.mark.skipif(not MONGODB, reason="set RATIONAL_TEST_MONGODB to a server")
def test_mongodb_keeps_the_guestbook(monkeypatch):
    pytest.importorskip("pymongo")
    monkeypatch.setenv("MONGODB_URL", MONGODB)
    module = load("mongo")
    module.app.on_startup(lambda: module.entries.delete_many({}))
    with TestClient(module.app) as client:
        assert client.http.get("/_rational/ready").json()["checks"]["mongodb"] == "ok"
        page = client.open("/")
        page.submit({"name": "Ada", "message": "Hello"})
        page.submit({"name": "Grace", "message": "Hi"})
        assert page.text.index("Grace: Hi") < page.text.index("Ada: Hello")
        assert client.http.get("/api/guestbook/by", params={"name": "Ada"}).json() == [
            {"name": "Ada", "message": "Hello"}
        ]
        assert page.submit({"name": "", "message": "x"}, check=False)["error"]["details"][0]["field"] == "name"


@pytest.mark.skipif(not KAFKA, reason="set RATIONAL_TEST_KAFKA to a server")
def test_kafka_carries_orders_from_the_page_to_the_reader(monkeypatch):
    pytest.importorskip("aiokafka")
    monkeypatch.setenv("KAFKA_BOOTSTRAP", KAFKA)
    module = load("kafka_orders")
    with TestClient(module.app) as client:
        page = client.open("/")
        for copies in ("1", "2"):
            page.submit({"product": "Rye bread", "copies": copies})
        assert "Ordered: 2 × Rye bread" in page.text

    async def read_two():
        read, done = [], asyncio.Event()

        async def handle(order):
            read.append((order.product, order.copies))
            if read[-2:] == [("Rye bread", 1), ("Rye bread", 2)]:
                done.set()

        reader = asyncio.create_task(module.read(handle))
        await asyncio.wait_for(done.wait(), 40)
        reader.cancel()

    asyncio.run(read_two())


def test_graphql_answers_and_changes_data():
    pytest.importorskip("strawberry")
    module = load("graphql_api")

    def ask(query, **more):
        return http.post("/graphql", json={"query": query, **more})

    http = TestClient(module.app).http
    by_author = "query($author: String) { books(author: $author) { title } }"
    assert ask(by_author, variables={"author": "Ada"}).json() == {
        "data": {"books": [{"title": "Notes on the Analytical Engine"}]}
    }
    added = ask('mutation { addBook(author: "Kurt", title: "On Undecidable Propositions") { author } }')
    assert added.json() == {"data": {"addBook": {"author": "Kurt"}}}
    assert "Kurt: On Undecidable Propositions" in http.get("/", headers=HTML).text
    assert ask("{ nothing }").json()["errors"][0]["message"].startswith("Cannot query field")
    for body in (b"{", b"[1]", b'{"query": 1}'):
        assert http.post("/graphql", content=body).status_code == 400


def test_graphql_refuses_another_sites_page():
    pytest.importorskip("strawberry")
    module = load("graphql_api")

    @module.app.endpoint("/sign-in")
    def sign_in(context):
        context.session["name"] = "Ada"  # from now on the browser sends a session cookie
        return module.Response()

    http = TestClient(module.app).http
    http.get("/sign-in")
    assert http.post("/graphql", json={"query": "{ books { title } }"}).status_code == 403
    token = {"X-RW-CSRF": http.get("/_rational/csrf").json()["csrf"]}
    assert http.post("/graphql", json={"query": "{ books { title } }"}, headers=token).status_code == 200
