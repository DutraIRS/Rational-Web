"""The split shape of the deployment guide: exported pages and the API as two programs behind one address."""

import socket
import subprocess
import sys
import threading
import time

import pytest
import uvicorn
from starlette.staticfiles import StaticFiles

from tests.browser._support import collect_errors, playwright
from tests.test_deploy import project  # noqa: F401 - a fixture

expect = playwright.expect
pytestmark = pytest.mark.browser


@pytest.fixture
def address(project):  # noqa: F811 - the fixture imported above
    """What a CDN does: /api/* goes to the API, everything else is a file."""
    subprocess.run([sys.executable, "front.py", "--export", "site"], check=True, capture_output=True)
    from api import app as api

    files = StaticFiles(directory="site", html=True)

    async def cdn(scope, receive, send):
        to_api = scope["type"] == "lifespan" or scope["path"].startswith("/api/")
        await (api if to_api else files)(scope, receive, send)

    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(cdn, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/"
    server.should_exit = True
    thread.join()


def test_an_exported_page_reads_and_signs_through_the_api(browser, address):
    page = browser.new_page()
    errors = collect_errors(page)
    page.goto(address)
    page.get_by_label("Name").fill("Ada")
    page.get_by_label("Message").fill("Hello")
    page.get_by_role("button", name="Sign").click()
    expect(page.get_by_text("Ada: Hello")).to_be_visible()
    expect(page.get_by_role("status")).to_have_text("Thank you")
    page.reload()
    expect(page.get_by_text("Ada: Hello")).to_be_visible()
    assert not errors
    page.close()
