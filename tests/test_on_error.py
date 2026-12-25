"""The app.on_error hook: pages, events, @remote methods, jobs, tasks and sockets all report."""

import anyio
from starlette.testclient import TestClient as StarletteClient

from rational import App, Button, Page, Socket, Text
from rational.backend import Service, remote
from rational.errors import ErrorInfo
from rational.jobs import Jobs
from rational.testing import TestClient


def make_app():
    app = App(secret_key="k" * 40)
    reported = []

    @app.on_error
    async def report(info: ErrorInfo):
        reported.append(info)

    @app.on_error
    def broken(info: ErrorInfo):  # a failing hook must not break error handling
        raise RuntimeError("hook itself is broken")

    @app.page("/boom")
    class Boom(Page):
        def render(self):
            raise ValueError("render exploded")
            return Text("never")

    class Greeter(Service):
        @remote
        async def fail(self) -> None:
            raise ValueError("remote exploded")

    @app.page("/remote")
    class RemotePage(Page):
        def render(self):
            return Text("remote page")

    app.service(Greeter)

    @app.page("/event")
    class EventPage(Page):
        def mount(self):
            self.count = 0

        async def handle_click(self):  # dispatched through the event protocol
            raise ValueError("event exploded")

        def render(self):
            return Button("go", on_click=self.handle_click)

    return app, reported


def test_page_errors_reach_the_hooks():
    app, reported = make_app()
    with TestClient(app, raise_server_exceptions=False) as client:  # no re-raise: read the 500 like a visitor
        response = client.http.get("/boom")
    assert response.status_code == 500 and response.text == "Internal Server Error"
    assert len(reported) == 1
    info = reported[0]
    assert info.kind == "page" and isinstance(info.exc, ValueError)
    assert "render exploded" in str(info.exc)
    assert info.request is not None and "/boom" in str(info.request.url)


def test_remote_errors_reach_the_hooks():
    app, reported = make_app()
    client = TestClient(app)
    answer = client.http.post("/api/greeter/fail", json={})
    assert answer.status_code == 500 and answer.json()["error"]["code"] == "internal"
    info = next(i for i in reported if i.kind == "remote")
    assert info.extra == {"service": "Greeter", "method": "fail"}
    assert "remote exploded" in str(info.exc)


def test_event_errors_reach_the_hooks():
    app, reported = make_app()
    client = TestClient(app)
    view = client.open("/event")
    view.click("go", check=False)
    info = next(i for i in reported if i.kind == "event")
    assert isinstance(info.exc, ValueError) and "event exploded" in str(info.exc)
    assert info.extra.get("handler")


def test_job_failures_reach_the_hooks():
    app = App(secret_key="k" * 40)
    jobs = Jobs(app)
    reported = []

    @app.on_error
    def report(info):
        reported.append(info)

    @jobs.job(retries=0)
    async def explode():
        raise ValueError("job exploded")

    async def run():
        await jobs.start()
        try:
            await explode.enqueue()
            await anyio.sleep(0.5)
        finally:
            await jobs.stop()

    anyio.run(run)
    info = next(i for i in reported if i.kind == "job")
    assert "job exploded" in str(info.exc)
    assert info.extra["job"].endswith("explode") and info.extra["final"] is True and info.request is None


def test_hooks_get_the_context_of_what_failed():
    app, reported = make_app()
    same_request = []

    @app.on_error
    def compare(info: ErrorInfo):  # while the hook runs: the context lets go of the request afterwards
        same_request.append(info.context is not None and info.context.request is info.request is not None)

    client = TestClient(app)
    client.open("/event").click("go", check=False)
    assert same_request == [True]
    assert reported[-1].context.request.url == reported[-1].request.url
    client.http.post("/api/greeter/fail", json={})
    assert reported[-1].context is not None


def test_background_task_errors_reach_the_hooks():
    app, reported = make_app()

    @app.page("/task")
    class Task(Page):
        async def fails(self):
            raise ValueError("task exploded")

        def start(self):
            self.run_task(self.fails)

        def render(self):
            return Button("start", on_click=self.start)

    with TestClient(app) as client:
        client.open("/task").click("start")
        client.http.get("/task")  # any later request gives the task time to run
    assert [(info.kind, str(info.exc)) for info in reported] == [("task", "task exploded")]


def test_socket_errors_reach_the_hooks():
    app, reported = make_app()

    class Broken(Socket):
        async def connect(self) -> None:
            raise ValueError("socket exploded")

    app.socket("/ws")(Broken)
    with StarletteClient(app).websocket_connect("/ws", headers={"origin": "http://testserver"}):
        pass
    assert [info.kind for info in reported] == ["socket"] and reported[0].extra["socket"] is Broken
