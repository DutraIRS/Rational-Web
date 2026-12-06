import os

import pytest

playwright = pytest.importorskip("playwright.sync_api")

ENGINE = os.environ.get("RATIONAL_BROWSER", "chromium")  # chromium, firefox or webkit


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        engine = getattr(p, ENGINE)
        browser = None
        # Chromium is the full browser in its new headless mode, as people run it: Playwright's default
        # "headless shell" cannot grant permissions such as notifications. An installed Edge or Chrome is
        # the same browser. The other engines need `playwright install`.
        channels = ("chromium", None, "msedge", "chrome") if ENGINE == "chromium" else (None,)
        for channel in channels:
            try:
                browser = engine.launch(channel=channel) if channel else engine.launch()
                break
            except Exception:
                continue
        if browser is None:
            pytest.skip(f"no {ENGINE} available: run `playwright install {ENGINE}`")
        yield browser
        browser.close()
