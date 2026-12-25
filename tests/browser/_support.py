"""Shared helpers for the real-browser tests."""

import socket
import threading
import time

import pytest

playwright = pytest.importorskip("playwright.sync_api")
uvicorn = pytest.importorskip("uvicorn")


def serve(app):
    # Handed to the server as it is: a port that is only chosen can be taken by others. It names its protocol, as
    # uvicorn's own sockets do: asyncio sends small answers at once (TCP_NODELAY) only on those.
    listener = socket.socket(proto=socket.IPPROTO_TCP)
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, args=([listener],), daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError("server did not start")
        time.sleep(0.02)
    return server, thread, f"http://127.0.0.1:{port}"


def collect_errors(page):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    return errors


def axe_problems(page):
    """What axe-core finds on the page as it is now: WCAG 2.2 level A and AA, and its best practices."""
    page.evaluate(pytest.importorskip("axe_playwright_python.sync_playwright").Axe().axe_script)
    return page.evaluate(
        """async () => {
          const tags = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"];
          // Not inside frames: the PDF viewer is the browser's, and Firefox reports axe's messages to it as errors.
          const { violations } = await axe.run(document, { runOnly: tags, iframes: false });
          return violations.flatMap((rule) => rule.nodes.map((node) => {
            const why = (node.any[0] || node.all[0] || node.none[0] || {}).message;
            return `${rule.id}: ${node.html.slice(0, 160)} (${why})`;
          }));
        }"""
    )
