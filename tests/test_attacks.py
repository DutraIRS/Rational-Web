"""What somebody attacking a site built with Rational Web would try, one test per attempt.

Each of these worked before the hardening round of 0.7. Attempts against one feature only (uploads, admin,
passkeys...) are tested next to that feature.
"""

import asyncio
import json
import re
import time
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, ValidationError
from starlette.testclient import TestClient as RawClient

from rational import App, Button, Column, FileInput, Form, Input, Limits, Page, State, Text, h, redirect
from rational.accounts import Accounts
from rational.backend import Service, remote
from rational.bots import HumanCheck, TooManyRequests, human, limit, parse_rate
from rational.client import ClientComponent
from rational.components.modelform import ModelForm
from rational.context import Context
from rational.jobs import MemoryJobStore
from rational.mail import Email, Mailer, Memory
from rational.notifications import MAX_DEVICES, Notifier
from rational.oauth import OAuth
from rational.security import Box, InvalidToken, hash_password, verify_password
from rational.session import Session
from rational.storage import LocalStorage
from rational.stores import MemorySessionDriver, PersistentSessionStore
from rational.stripe import Stripe
from rational.testing import TestClient
from rational.twofactor import TwoFactor, new_secret, totp
from rational.webpush import PushError, WebPush, new_vapid_key

SECRET = "k" * 40


# -- cookies and sessions --------------------------------------------------------------------------------


def test_a_signed_or_encrypted_value_cannot_be_moved_to_another_cookie():
    app = App(secret_key=SECRET)

    @app.endpoint("/set", csrf=False)
    async def set_(ctx):
        ctx.cookies.set("draft", {"role": "owner"}, signed=True)
        ctx.cookies.set("note", {"role": "owner"}, encrypted=True)
        return PlainTextResponse("")

    @app.endpoint("/read", csrf=False)
    async def read(ctx):
        names = {"signed": ("draft", "role"), "encrypted": ("note", "sealed_role")}
        found = {name: ctx.cookies.get(name, **{how: True}) for how, pair in names.items() for name in pair}
        return PlainTextResponse(json.dumps(found))

    client = RawClient(app)
    client.get("/set")
    client.cookies.set("role", client.cookies["draft"])  # what the visitor wrote, in the cookie the app trusts
    client.cookies.set("sealed_role", client.cookies["note"])
    mine = {"role": "owner"}
    assert client.get("/read").json() == {"draft": mine, "role": None, "note": mine, "sealed_role": None}


def test_an_encrypted_value_gets_old(monkeypatch):
    box = Box(SECRET)
    dated, undated = box.seal("x", dated=True), box.seal("x")
    assert box.open(dated) == box.open(dated, max_age=60) == box.open(undated) == "x"
    with pytest.raises(InvalidToken):
        box.open(undated, max_age=60)  # nobody knows how old it is
    later = time.time() + 61
    monkeypatch.setattr("rational.security.time.time", lambda: later)
    assert box.open(dated) == "x"
    with pytest.raises(InvalidToken):
        box.open(dated, max_age=60)


@pytest.mark.parametrize("persistent", [False, True])
def test_using_a_stolen_session_id_does_not_keep_it_alive(persistent, monkeypatch):
    driver = MemorySessionDriver()
    app = App(secret_key=SECRET, session_store=PersistentSessionStore(driver) if persistent else None)

    @app.endpoint("/login", csrf=False)
    async def login(ctx):
        ctx.session.login(7)
        return PlainTextResponse("in")

    @app.endpoint("/me", csrf=False)
    async def me(ctx):
        session = ctx.peek_session()
        return PlainTextResponse(str(session.user if session is not None else None))

    client = RawClient(app)
    client.get("/login")
    stolen = {"cookie": f"rw_sid={client.cookies['rw_sid']}"}
    start, shift = time.time, 0.0
    monkeypatch.setattr(time, "time", lambda: start() + shift)
    shift = 23 * 3600.0
    assert RawClient(app).get("/me", headers=stolen).text == "7"
    shift = 25 * 3600.0  # the owner's browser dropped its cookie an hour ago
    assert RawClient(app).get("/me", headers=stolen).text == "None"
    if persistent:  # the record says when the session began: a worker that never saw it knows too
        other = App(secret_key=SECRET, session_store=PersistentSessionStore(driver))
        assert asyncio.run(other.load_session(SimpleNamespace(cookies={"rw_sid": client.cookies["rw_sid"]}))) is None


def test_signing_in_as_somebody_else_leaves_nothing_of_the_first_user():
    session = Session("s")
    session["cart"] = [1]
    session.login({"id": 1, "name": "Ada"})
    assert session["cart"] == [1]  # an anonymous visitor keeps their cart
    session["org"], session.state["Draft.text"] = "ada's", "secret"
    session.login({"id": 1, "name": "Ada Lovelace"})  # the same person: the profile changed
    assert session["org"] == "ada's"
    session.login({"id": 2, "name": "Bob"})
    assert dict(session) == {"rw.user": {"id": 2, "name": "Bob"}} and session.state == {}


# -- guessing and flooding ----------------------------------------------------------------------------------


async def test_two_factor_codes_cannot_be_guessed_by_signing_in_again_and_again(monkeypatch):
    now = 1_800_000_000.0
    monkeypatch.setattr("rational.twofactor.time.time", lambda: now)
    two_factor, secret = TwoFactor(App(secret_key=SECRET), attempts_per_hour=20), new_secret()
    right = totp(secret, now)
    wrong = "000000" if right != "000000" else "111111"
    for n in range(4):  # the password again, in a new browser each time: five more tries
        session = Session(f"s{n}")
        two_factor.begin(session, 1)
        assert session.rotated  # as login(): an id planted before is worth nothing
        for _ in range(5):
            assert await two_factor.complete(session, wrong, secret) is None
    session = Session("last")
    two_factor.begin(session, 1)
    assert await two_factor.complete(session, right, secret) is None  # 20 tries this hour: not even the right one
    assert await two_factor.verify(right, secret, user_id=2) is not None  # another account is not affected
    monkeypatch.setattr("rational.twofactor.time.time", lambda: now + 3600)
    assert await two_factor.complete(session, totp(secret, now + 3600), secret) is None  # too late for this one
    assert await two_factor.verify(totp(secret, now + 3600), secret, user_id=1) is not None


def test_a_limit_per_user_follows_the_user_not_what_else_the_token_says():
    app = App(secret_key=SECRET)
    calls = []

    @app.authenticate
    def who(ctx):
        return json.loads(ctx.request.headers["x-user"])  # the claims of a token, new at every refresh

    @app.service
    class Reports(Service):
        @remote(method="GET", auth="required")
        @limit("2/minute", per="user")
        async def make(self) -> int:
            calls.append(1)
            return len(calls)

    client = RawClient(app)
    statuses = [
        client.get("/api/reports/make", headers={"x-user": json.dumps({"sub": "7", "iat": n})}).status_code
        for n in range(4)
    ]
    assert statuses == [200, 200, 429, 429]


async def test_attempts_on_one_account_count_together_and_refused_calls_cost_no_write():
    app = App(secret_key=SECRET)
    writes = []

    class Counting(MemorySessionDriver):
        async def cas(self, *args):
            writes.append(args)
            return await super().cas(*args)

    app.limiter.driver = Counting()
    spec = parse_rate("3/hour")

    async def attempt(address: str, account: str) -> bool:
        context = Context(app, SimpleNamespace(client=SimpleNamespace(host=address)))
        try:
            await app.limiter.hit("sign-in", spec, context, key=account)
        except TooManyRequests:
            return False
        return True

    assert [await attempt(f"203.0.113.{n}", "ada@example.com") for n in range(6)] == [True] * 3 + [False] * 3
    assert len(writes) == 3
    assert await attempt("203.0.113.9", "bob@example.com")


def test_passwordless_accounts_take_as_long_to_refuse(monkeypatch):
    hashed = []
    monkeypatch.setattr("rational.security.hash_password", lambda password: hashed.append(password) or "x")
    for stored in (None, "", "!"):  # no such user; one who signs in with Google; a disabled password
        assert verify_password("guess", stored) is False
    assert hashed == ["guess"] * 3
    monkeypatch.undo()
    assert verify_password("right", hash_password("right"))


# -- account emails ---------------------------------------------------------------------------------------


class Members(Accounts):
    def __init__(self, app, mailer):
        super().__init__(app, mailer, base_url="https://shop.example")
        self.user = SimpleNamespace(id=1, email="old@example.com", password=hash_password("first password"))

    async def find(self, email):
        return self.user if email == self.user.email else None

    async def get(self, user_id):
        return self.user

    async def save_password(self, user, password_hash):
        user.password = password_hash


@pytest.fixture
def members():
    app = App(secret_key=SECRET)
    return Members(app, Mailer(app, Memory(), sender="Shop <shop@example.com>"))


async def _token(members, send) -> str:
    """The token in the link that ``send`` emails."""
    await send(members.user.email)
    return re.search(r"token=([\w.\-]+)", members.mailer.backend.outbox[-1].text).group(1)


async def test_links_in_an_old_mailbox_stop_working_when_the_address_changes(members):
    reset = await _token(members, members.send_reset)
    sign_in = await _token(members, members.send_sign_in_link)
    members.user.email = "new@example.com"
    with pytest.raises(InvalidToken):
        await members.reset(reset, "attacker's choice")
    with pytest.raises(InvalidToken):
        await members.sign_in(sign_in)


async def test_a_reset_link_works_once_even_when_opened_twice_at_the_same_time(members):
    token = await _token(members, members.send_reset)
    outcomes = await asyncio.gather(
        members.reset(token, "the owner's"), members.reset(token, "somebody's"), return_exceptions=True
    )
    assert sum(isinstance(outcome, InvalidToken) for outcome in outcomes) == 1


async def test_a_new_password_changes_the_session_stamp(members):
    before = members.session_stamp(members.user)
    assert before == members.session_stamp(members.user) and members.user.password not in before
    await members.reset(await _token(members, members.send_reset), "a new password")
    assert members.session_stamp(members.user) != before


async def test_the_store_does_not_hold_the_addresses_people_type(members):
    await members.send_reset("x" * 60_000 + "@example.com")
    assert all(len(key) < 255 and "example.com" not in key for key in members.store._items)


def test_a_job_store_passed_where_codes_are_remembered_is_refused():
    app = App(secret_key=SECRET)
    with pytest.raises(TypeError, match="key-value store"):
        TwoFactor(app, store=MemoryJobStore())


@pytest.mark.parametrize("field", ["to", "cc", "bcc"])
def test_one_recipient_is_one_address(field):
    message = {"sender": "a@b.example", "to": ["a@b.example"], "subject": "x", "html": "", "text": ""}
    Email(**{**message, field: ['"Lovelace, Ada" <ada@example.com>']})
    with pytest.raises(ValidationError, match="each item is one address"):
        Email(**{**message, field: ["me@evil.example,boss@corp.example"]})


# -- notifications ------------------------------------------------------------------------------------------


P256DH = "B" + "A" * 86  # 65 bytes
AUTH = "A" * 22  # 16 bytes
FCM = "https://fcm.googleapis.com/fcm/send/"


def _subscription(name="x", p256dh=P256DH, auth=AUTH):
    return {"endpoint": name if "://" in name else FCM + name, "keys": {"p256dh": p256dh, "auth": auth}}


@pytest.mark.parametrize(
    "bad",
    [
        _subscription(p256dh="A"),
        _subscription(p256dh="é"),
        _subscription(auth="AAAA"),
        _subscription("é"),
        _subscription("https://["),
        _subscription("x" * 2000),
    ],
)
def test_a_malformed_push_subscription_is_refused_when_it_is_made(bad):
    pytest.importorskip("cryptography")
    push = WebPush(private_key=new_vapid_key(), contact="mailto:a@b.example")
    push.check(_subscription())
    with pytest.raises(PushError):
        push.check(bad)


async def test_one_users_broken_device_does_not_stop_the_announcement(monkeypatch, caplog):
    pytest.importorskip("cryptography")
    app = App(secret_key=SECRET)
    push = WebPush(private_key=new_vapid_key(), contact="mailto:a@b.example")
    notifier = Notifier(app, web_push=push)
    reached = []

    async def send(subscription, message):
        if "mallory" in subscription["endpoint"]:
            raise ValueError("whatever a stored subscription can cause")
        reached.append(subscription["endpoint"])

    monkeypatch.setattr(push, "send", send)
    for name in ("mallory", "ada"):
        await notifier.subscribe(name, _subscription(name))
    for name in ("mallory", "ada"):
        await notifier.send(name, "Maintenance tonight")
    assert reached == [FCM + "ada"] and "web push to user mallory failed" in caplog.text


async def test_a_user_cannot_make_the_server_push_to_a_thousand_devices():
    pytest.importorskip("cryptography")
    app = App(secret_key=SECRET)
    notifier = Notifier(app, web_push=WebPush(private_key=new_vapid_key(), contact="mailto:a@b.example"))
    for n in range(MAX_DEVICES + 5):
        await notifier.subscribe(1, _subscription(str(n)))
    await notifier.subscribe(1, _subscription(str(MAX_DEVICES + 4)))  # the same device again takes no place
    held = [s["endpoint"] for s in await notifier.store.subscriptions("1")]
    assert len(held) == MAX_DEVICES and FCM + str(MAX_DEVICES + 4) in held


# -- routes that call other services ------------------------------------------------------------------------


def test_checkout_links_and_provider_sign_ins_are_limited_per_address(monkeypatch):
    app = App(secret_key=SECRET)
    stripe = Stripe(app, secret_key="sk_x", base_url="https://shop.example")
    stripe.checkout_rate = parse_rate("2/minute")
    oauth = OAuth(app, base_url="https://shop.example", on_login=lambda ctx, person: None)
    oauth.rate = parse_rate("2/minute")
    calls = []

    class Provider:
        name, client_id, scopes, extra_params = "idp", "id", (), {}
        response_mode, pkce, authorize_url = "", True, "https://idp.example/a"

        async def endpoints(self):
            calls.append("idp")

    oauth.add(Provider())

    async def checkout(**params):
        calls.append("stripe")
        return {"url": "https://checkout.stripe.example/"}

    monkeypatch.setattr(stripe, "checkout", checkout)
    link = stripe.checkout_url(line_items=[], mode="payment")
    client = RawClient(app, follow_redirects=False)
    assert [client.get(link).status_code for _ in range(4)] == [303, 303, 429, 429]
    assert [client.get("/auth/idp/login").status_code for _ in range(4)] == [303, 303, 429, 429]
    assert calls == ["stripe"] * 2 + ["idp"] * 2


async def test_a_provider_sign_in_can_go_on_to_the_second_factor(monkeypatch):
    app = App(secret_key=SECRET)

    async def on_login(ctx, person):
        ctx.session["half"] = person
        raise redirect("/login/code")

    oauth = OAuth(app, base_url="https://shop.example", on_login=on_login)
    oauth.add(SimpleNamespace(name="idp", response_mode=""))

    async def person(*args):
        return "ada"

    monkeypatch.setattr(oauth, "_person", person)
    client = RawClient(app, follow_redirects=False)
    flow = {"provider": "idp", "state": "s", "nonce": "n", "verifier": "v", "next": "/"}
    client.cookies.set("rw_oauth", app.signer("rational.oauth.flow").sign(flow))
    answer = client.get("/auth/idp/callback?state=s&code=c")
    assert (answer.status_code, answer.headers["location"]) == (303, "/login/code")
    session = app.sessions.get(client.cookies["rw_sid"])
    assert session["half"] == "ada" and session.user is None


# -- events ------------------------------------------------------------------------------------------------


class Account(BaseModel):
    name: str
    role: str = "member"
    is_admin: bool = Field(False, alias="isAdmin")
    note: str = Field("", exclude=True)


def _page(render, **handlers):
    app = App(secret_key=SECRET)
    app.page("/")(type("Home", (Page,), {"render": render, **handlers}))
    return TestClient(app).open("/")


def test_a_field_left_out_of_a_model_form_cannot_be_set():
    got = []

    def save(self, account: Account):
        got.append(account)

    def render(self):
        return ModelForm(Account, exclude=("role", "is_admin"), on_submit=self.save)

    view = _page(render, save=save)
    assert [i.get("name") for i in view.dom.find_all("input")] == ["name"]
    view.submit({"name": "eve", "role": "owner", "isAdmin": "true", "is_admin": "true", "note": "x"})
    assert got == [Account(name="eve")]


def test_a_disabled_control_runs_nothing():
    def save(self, account: Account): ...

    def render(self):
        return Column(
            Button("Delete", disabled=True, on_click=lambda: None),
            ModelForm(Account, disabled=True, on_submit=self.save),
            h("input", disabled="disabled", on_change=lambda value: None),
            FileInput("Plan limit reached", disabled=True, on_upload=lambda file: None),
            Button("Fine", disabled=False, on_click=lambda: None),
        )

    app = App(secret_key=SECRET, storage=LocalStorage("unused"))
    app.page("/")(type("Home", (Page,), {"render": render, "save": save}))
    TestClient(app).open("/")
    (runtime,) = app.pages.values()
    assert [handler.event for handler in runtime.handlers.values()] == ["click"]


@pytest.mark.parametrize("payload", [{}, {"form": None}, {"form": [["name", "x"]]}, {"form": "x"}])
def test_a_submit_without_its_form_does_not_skip_the_bot_checks(payload):
    ran = []

    @human
    def save(self):
        ran.append(1)

    def render(self):
        return Form(Input("Name", name="name"), HumanCheck(), Button("Send", type="submit"), on_submit=self.save)

    view = _page(render, save=save)
    handler = view.dom.find_all("form")[0].attrs["data-rw-on-submit"]
    assert view.fire(handler, payload, check=False)["error"]["code"] == "not_human"
    assert not ran


def test_human_guards_a_submit_and_nothing_else():
    @human
    def click(self): ...

    app = App(secret_key=SECRET)
    app.page("/")(type("Home", (Page,), {"click": click, "render": lambda self: Button("x", on_click=self.click)}))
    with pytest.raises(TypeError, match="@human"):
        TestClient(app).open("/")


def test_json_nested_too_deeply_is_a_bad_request_not_an_error():
    app = App(secret_key=SECRET)
    heard = []
    app.on_error(heard.append)
    answer = RawClient(app).post("/_rational/event", content="[" * 60_000)
    assert answer.status_code == 400 and not heard


@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "1e999"])
def test_a_number_that_is_not_one_does_not_get_into_the_state(value):
    class Home(Page):
        amount = State(1.0)

        def render(self):
            return Column(Input("Amount", bind=self.bind("amount")), Text(f"amount={self.amount}"))

    app = App(secret_key=SECRET)
    app.page("/")(Home)
    view = TestClient(app).open("/")
    field = view.field("Amount")
    handler = next(v for k, v in field.attrs.items() if k.startswith("data-rw-on-"))
    view.fire(handler, {"value": value}, check=False)
    assert "amount=1.0" in view.text


def test_half_a_character_in_a_message_does_not_take_the_page_down_for_everyone():
    messages = []
    app = App(secret_key=SECRET)

    @app.page("/")
    class Chat(Page):
        def say(self, text):
            messages.append(text)

        def render(self):
            return Column(*map(Text, messages), Input("Say", on_input=self.say))

    @app.service
    class Api(Service):
        @remote
        async def say(self, text: str) -> int:
            messages.append(text)
            return 1

    client = TestClient(app)
    view = client.open("/")
    event = {"v": 1, "page": view.manifest["page"], "rev": view.manifest["rev"], "payload": {"value": "\ud83d"}}
    event["handler"] = view.field("Say").attrs["data-rw-on-input"]
    headers = {"X-RW-CSRF": view.manifest["csrf"], "Content-Type": "application/json"}
    assert client.http.post("/_rational/event", content=json.dumps(event), headers=headers).status_code == 200
    body = json.dumps({"text": "\ud83d\ud83d!"})
    assert client.http.post("/api/api/say", content=body, headers=headers).status_code == 200
    assert messages == ["\ufffd", "\ufffd\ufffd!"]
    assert RawClient(app).get("/").status_code == 200


def test_the_body_limit_has_one_exception_not_every_path_that_ends_like_it():
    app = App(secret_key=SECRET, limits=Limits(max_request_bytes=1000))

    @app.endpoint("/hooks/{rest:path}", methods=["POST"], csrf=False)
    async def hook(ctx):
        return PlainTextResponse(str(len(await ctx.request.body())))

    client = RawClient(app)
    assert client.post("/hooks/a", content=b"x" * 2000).status_code == 413
    assert client.post("/hooks/_rational/upload", content=b"x" * 2000).status_code == 413


def test_redirects_in_an_endpoint_stay_under_the_sub_path():
    app = App(secret_key=SECRET)

    @app.endpoint("/go")
    async def go(ctx):
        raise redirect("/there")

    client = RawClient(app, root_path="/shop", follow_redirects=False)
    answer = client.get("/shop/go")
    assert (answer.status_code, answer.headers["location"]) == (303, "/shop/there")


# -- what a @remote method sends -----------------------------------------------------------------------------


@dataclass
class Person:
    name: str
    password_hash: str


class PublicPerson(BaseModel):
    name: str


class Directory(Service):
    @remote(method="GET")
    async def find(self, name: str) -> PublicPerson:
        return Person(name, "scrypt$secret")

    @remote(method="GET")
    async def everyone(self) -> list[PublicPerson]:
        return [Person("ada", "scrypt$secret")]

    @remote(method="GET")
    async def nothing(self) -> None:
        return Person("ada", "scrypt$secret")

    @remote(method="GET")
    async def whole(self) -> Any:
        return Person("ada", "scrypt$secret")

    @remote(method="GET")
    async def file(self) -> Response:
        return PlainTextResponse("a,b")


class PersonCard(ClientComponent):
    found = State(factory=list)

    async def mount(self):
        self.found = [
            await self.remote(Directory.find, name="ada"),
            await self.remote(Directory.everyone),
            await self.remote(Directory.nothing),
        ]

    def render(self):
        return Text(self.found[0]["name"] if self.found else "")


def test_a_remote_method_sends_only_what_its_return_type_names():
    app = App()
    app.service(Directory)
    http = TestClient(app).http
    assert http.get("/api/directory/find?name=ada").json() == {"name": "ada"}
    assert http.get("/api/directory/everyone").json() == [{"name": "ada"}]
    assert http.get("/api/directory/nothing").json() is None
    assert http.get("/api/directory/whole").json() == {"name": "ada", "password_hash": "scrypt$secret"}  # as asked
    assert http.get("/api/directory/file").text == "a,b"


def test_the_first_render_of_a_client_component_holds_no_more_than_the_endpoint_sends():
    app = App()
    app.service(Directory)

    @app.page("/")
    class Home(Page):
        def render(self):
            return PersonCard()

    view = TestClient(app).open("/")
    (island,) = view.dom.find_all("rw-island")
    assert json.loads(island.attrs["data-rw-state"]) == {"found": [{"name": "ada"}, [{"name": "ada"}], None]}
    assert "scrypt" not in view.html


def test_a_remote_method_must_say_what_it_sends():
    class Users(Service):
        @remote(method="GET")
        def find(self, name: str):
            return Person(name, "scrypt$secret")

    with pytest.raises(TypeError, match=r"Users\.find .* without a return type"):
        App().service(Users)
