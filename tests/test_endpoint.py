"""Plain HTTP endpoints (``App.endpoint``): raw routes for callers that are not the app's browser —
a mail client's one-click unsubscribe (RFC 8058), a webhook."""

import asyncio
import threading

import pytest
from fastapi.responses import PlainTextResponse, Response
from starlette.testclient import TestClient as RawClient

from rational import App, Button, Limits, Page, redirect, timeout
from rational.bots import limit
from rational.errors import ErrorInfo
from rational.stores import MemorySessionDriver, PersistentSessionStore
from rational.testing import TestClient

SECRET = "k" * 40


def make_app():
    app = App(secret_key=SECRET)
    heard: list[ErrorInfo] = []

    @app.on_error
    async def hear(info: ErrorInfo):
        heard.append(info)

    @app.endpoint("/email/unsubscribe", methods=["POST"], csrf=False)
    async def one_click(context) -> Response:
        if context.request.query_params.get("t") != "good":
            return PlainTextResponse("unknown link", status_code=404)
        return Response(status_code=200)

    @app.endpoint("/health.txt")
    def health(context) -> Response:
        return PlainTextResponse(f"ok {context.request.url.path}")

    @app.endpoint("/boom", methods=["POST"], csrf=False)
    async def boom(context) -> Response:
        raise ValueError("endpoint exploded")

    @app.endpoint("/moved", methods=["POST"], csrf=False)
    async def moved(context) -> Response:
        raise redirect("/somewhere")

    @app.endpoint("/gone", methods=["POST"], csrf=False)
    async def gone(context) -> Response:
        from rational import NotFound

        raise NotFound

    @app.endpoint("/either", methods=["POST", "GET"])
    def either(context) -> Response:
        return PlainTextResponse(context.request.method)

    @app.endpoint("/whoops", methods=["POST"], csrf=False)
    async def whoops(context):
        return "not a response"

    return app, heard


def test_an_endpoint_answers_a_form_post_with_no_cookies_and_no_csrf():
    app, _ = make_app()
    raw = RawClient(app)
    assert raw.post("/email/unsubscribe?t=good", data={"List-Unsubscribe": "One-Click"}).status_code == 200
    assert raw.post("/email/unsubscribe", data={}).status_code == 404  # the handler authenticates the caller


def test_an_endpoint_gets_the_context_and_a_def_handler_works():
    app, _ = make_app()
    assert RawClient(app).get("/health.txt").text == "ok /health.txt"


def test_an_endpoint_takes_several_methods_and_a_wrong_verb_is_405():
    app, _ = make_app()
    raw = RawClient(app)
    assert raw.get("/either").text == "GET" and raw.post("/either").text == "POST"
    assert raw.put("/either").status_code == 405


def test_a_raising_endpoint_is_reported_as_an_endpoint_and_answers_500():
    app, heard = make_app()
    answer = RawClient(app, raise_server_exceptions=False).post("/boom")
    assert answer.status_code == 500 and answer.json()["error"]["code"] == "internal"
    assert heard[-1].kind == "endpoint" and "endpoint exploded" in str(heard[-1].exc)
    assert heard[-1].request is not None and heard[-1].context is not None


def test_redirect_and_not_found_become_their_own_answers_and_report_nothing():
    app, heard = make_app()
    raw = RawClient(app)
    moved = raw.post("/moved", follow_redirects=False)
    assert moved.status_code == 303 and moved.headers["location"] == "/somewhere"
    gone = raw.post("/gone")
    assert gone.status_code == 404 and gone.json()["error"]["code"] == "not_found"
    assert heard == []  # they answer the request on purpose: no error


def test_a_handler_that_returns_something_else_is_a_reported_type_error():
    app, heard = make_app()
    answer = RawClient(app, raise_server_exceptions=False).post("/whoops")
    assert answer.status_code == 500
    assert heard[-1].kind == "endpoint" and "not a Response" in str(heard[-1].exc)


def test_the_default_csrf_check_holds():
    app = App(secret_key=SECRET)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Button("do", on_click=lambda: None)

    @app.endpoint("/protected", methods=["POST"])
    async def protected(context) -> Response:
        return PlainTextResponse(f"hello {context.session.user}")

    signed = TestClient(app)
    token = signed.open("/").manifest["csrf"]
    assert signed.http.post("/protected", headers={"X-RW-CSRF": token}).text == "hello None"
    assert signed.http.post("/protected", headers={"X-RW-CSRF": "wrong"}).status_code == 403
    stranger = RawClient(app)
    assert stranger.post("/protected").status_code == 200  # no cookies: nothing to forge
    assert stranger.post("/protected", cookies={"rw_sid": signed.http.cookies.get("rw_sid")}).status_code == 403


def test_the_methods_must_be_http_verbs():
    app = App()
    with pytest.raises(ValueError, match="HTTP verbs"):
        app.endpoint("/bad", methods=["TELEPORT"])
    with pytest.raises(ValueError, match="HTTP verbs"):
        app.endpoint("/bad", methods=[])


# -- an endpoint is a handler like the others ----------------------------------------------------------------


def session_app(store=None):
    app = App(secret_key=SECRET, session_store=store, limits=Limits(handler_timeout=5))
    threads = []

    @app.page("/")
    class Home(Page):
        def mount(self):
            self.context.session.setdefault("cart", [])

        def render(self):
            return "home"

    @app.endpoint("/cart")
    def show(context) -> Response:
        threads.append(threading.current_thread() is threading.main_thread() or asyncio_runs_here())
        return PlainTextResponse(",".join(context.session["cart"]))

    @app.endpoint("/cart/add", methods=["POST"], csrf=False)
    async def add(context) -> Response:
        context.session["cart"] = [*context.session["cart"], "book"]
        return Response(status_code=204)

    @app.endpoint("/limited")
    @limit("2/minute")
    async def limited(context) -> Response:
        return Response()

    @app.endpoint("/slow")
    @timeout(0.05)
    async def slow(context) -> Response:
        await asyncio.sleep(5)
        return Response()

    return app, threads


def asyncio_runs_here() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def test_a_browser_with_a_session_may_open_an_endpoint_as_a_plain_link():
    app, threads = session_app()
    client = RawClient(app)
    assert client.get("/").status_code == 200 and "rw_sid" in client.cookies
    assert client.get("/cart").status_code == 200  # a link carries no CSRF header, and a GET changes nothing
    assert threads == [False]  # a plain function: on a worker thread, not on the event loop


def test_what_an_endpoint_changes_in_the_session_reaches_the_other_workers():
    driver = MemorySessionDriver()
    ours, theirs = (RawClient(session_app(PersistentSessionStore(driver))[0]) for _ in range(2))
    ours.get("/")
    theirs.cookies.set("rw_sid", ours.cookies["rw_sid"])
    assert theirs.get("/cart").text == ""
    ours.post("/cart/add")
    assert theirs.get("/cart").text == "book"


def test_limits_and_timeouts_apply_to_an_endpoint():
    client = RawClient(session_app()[0])
    assert [client.get("/limited").status_code for _ in range(3)] == [200, 200, 429]
    late = client.get("/slow")
    assert late.status_code == 504 and late.json()["error"]["code"] == "timeout"
