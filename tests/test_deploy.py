"""The deployment guide's app and files (``docs/deploy/code``) do what the guide says."""

import json
import re
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest
from starlette.testclient import TestClient as Http

from rational.testing import TestClient

CODE = Path(__file__).resolve().parent.parent / "docs" / "deploy" / "code"
HTML = {"accept": "text/html"}
ENTRY = {"name": "Ada", "message": "Hello"}


@pytest.fixture
def project(tmp_path, monkeypatch):
    """The guide's files in a folder of their own, with a migrated database."""
    folder = tmp_path / "guestbook"
    shutil.copytree(CODE, folder, ignore=shutil.ignore_patterns("__pycache__", "*.db"))
    shutil.copy(CODE / "azure" / "function_app.py", folder)
    monkeypatch.chdir(folder)
    monkeypatch.syspath_prepend(str(folder))
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///guestbook.db")
    monkeypatch.setenv("RATIONAL_SECRET_KEY", "a-secret-for-the-deployment-guide-0123456789")
    names = ("guestbook", "app", "api", "front", "function_app")
    for name in names:
        monkeypatch.delitem(sys.modules, name, raising=False)
    subprocess.run([sys.executable, "-m", "rational", "db", "upgrade", "app.py"], check=True, capture_output=True)
    yield folder
    for name in names:
        sys.modules.pop(name, None)


def test_the_server_answers_pages_events_and_the_api(project):
    from app import app

    with TestClient(app) as client:
        client.open("/").submit(ENTRY)
        assert "Ada: Hello" in client.open("/").text
        assert client.http.get("/api/guestbook/entries").json() == [ENTRY]
        assert client.http.get("/_rational/ready").json()["checks"]["database"] == "ok"


def test_the_api_answers_without_pages_or_a_session(project):
    from api import app

    with Http(app) as http:
        assert http.post("/api/guestbook/sign", json=ENTRY).status_code == 200
        assert http.get("/api/guestbook/entries").json() == [ENTRY]
        assert http.post("/api/guestbook/sign", json={"name": "", "message": "x"}).status_code == 422
        assert http.get("/", headers=HTML).status_code == 404
        assert not http.cookies


def test_the_pages_are_written_as_files_that_name_no_other_server(project):
    subprocess.run([sys.executable, "front.py", "--export", "site"], check=True, capture_output=True)
    page = (project / "site" / "index.html").read_text("utf-8")
    assert "Guestbook" in page
    assert (project / "site" / "404.html").exists()
    assert not re.search(r"""(src|href)=["']https?://""", page)


async def test_the_azure_function_runs_startup_events_and_the_api(project):
    func = pytest.importorskip("azure.functions")
    from function_app import app

    [function] = app.get_functions()
    call, trigger = function.get_user_function(), function.get_trigger()
    assert (trigger.auth_level.name, trigger.route) == ("ANONYMOUS", "/{*route}")

    async def ask(method, path, body=b""):
        request = func.HttpRequest(
            method=method,
            url=f"https://guestbook.example{path}",
            body=body,
            headers={"content-type": "application/json"},
        )
        return await call(request, func.Context)

    signed = await ask("POST", "/api/guestbook/sign", json.dumps(ENTRY).encode())
    assert signed.status_code == 200
    assert json.loads((await ask("GET", "/api/guestbook/entries")).get_body()) == [ENTRY]
    assert b"Ada: Hello" in (await ask("GET", "/")).get_body()


def test_the_configuration_files_are_valid_json():
    names = {path.name for path in CODE.rglob("*.json") if json.loads(path.read_text("utf-8"))}
    assert names >= {"host.json", "staticwebapp.config.json", "firebase.json"}


def private_networks(cloud: str) -> str:
    return re.search(r"^PROXIES=(\S+)$", (CODE / cloud / "settings.sh").read_text("utf-8"), re.MULTILINE)[1]


@pytest.mark.parametrize(
    ("trusted", "proxy", "visitor"),
    [
        ("*", "10.0.0.7", "6.6.6.6"),
        ("172.31.0.0/16", "172.31.4.1", "203.0.113.9"),
        ("192.168.0.0/16", "10.0.0.7", "10.0.0.7"),
        *[(private_networks("azure"), proxy, "203.0.113.9") for proxy in ("10.0.0.7", "100.100.0.4", "169.254.1.1")],
        (private_networks("gcp"), "169.254.1.1", "203.0.113.9"),
        (private_networks("gcp"), "198.51.100.1", "198.51.100.1"),
    ],
)
async def test_which_address_the_server_believes(trusted, proxy, visitor):
    """Why the guide gives the proxy's networks, not ``*``: with ``*`` a visitor chooses the address."""
    if version("uvicorn").startswith(("0.27", "0.28", "0.29", "0.30")):
        pytest.skip("this uvicorn does not read networks: the guide's requirements.txt asks for a newer one")
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    seen = {}

    async def app(scope, receive, send):
        seen.update(scope)

    forged_then_real = [(b"x-forwarded-for", b"6.6.6.6, 203.0.113.9")]
    scope = {"type": "http", "client": (proxy, 1), "scheme": "http", "headers": forged_then_real}
    await ProxyHeadersMiddleware(app, trusted_hosts=trusted)(scope, None, None)
    assert seen["client"][0] == visitor


def test_the_guides_own_tests_pass(project):
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        check=False,
        cwd=project,
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stdout + run.stderr


def test_every_workflow_calls_scripts_that_exist():
    yaml = pytest.importorskip("yaml")
    for file in (CODE / "workflows").glob("*.yml"):
        jobs = yaml.safe_load(file.read_text(encoding="utf-8"))["jobs"]
        assert "test" in jobs
        for step in jobs.get("deploy", {}).get("steps", []):
            command = step.get("run", "").split()
            assert command[:1] != ["bash"] or (CODE / command[1]).is_file(), (file.name, command)


def test_compose_publishes_only_the_proxy():
    yaml = pytest.importorskip("yaml")
    services = yaml.safe_load((CODE / "compose.yaml").read_text(encoding="utf-8"))["services"]
    assert [name for name, service in services.items() if "ports" in service] == ["caddy"]
    assert services["app"]["environment"]["FORWARDED_ALLOW_IPS"] == "*"
