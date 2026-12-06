"""TEMPORARY: records how each engine's native controls behave on the CI machines. Deleted after one run."""

import json
import sys

import pytest

from rational import App, DatePicker, Main, Page, RadioGroup, State, Text
from tests.browser._support import serve

pytestmark = pytest.mark.browser


def make_app():
    app = App()

    @app.page("/")
    class Home(Page):
        title = "Probe"
        plan = State("free")
        day = State(None)

        def pick(self, value):
            self.day = value

        def render(self):
            return Main(
                RadioGroup("Plan", [("free", "Free"), ("pro", "Pro")], bind=self.bind("plan"), direction="horizontal"),
                DatePicker("Start", value=self.day, on_change=self.pick),
                Text(f"day={self.day}", id="out"),
            )

    return app


def state(page):
    return page.evaluate(
        """() => ({
          type: document.querySelector('input[name=start]').type,
          value: document.querySelector('input[name=start]').value,
          active: document.activeElement && (document.activeElement.name || document.activeElement.tagName),
          out: document.querySelector('#out').textContent,
          free: document.querySelector('input[value=free]').checked,
          pro: document.querySelector('input[value=pro]').checked,
        })"""
    )


def test_probe(browser):
    server, thread, url = serve(make_app())
    facts = {"engine": browser.browser_type.name, "platform": sys.platform}
    page = browser.new_page()
    page.goto(url)
    facts["locale"] = page.evaluate("() => [navigator.language, Intl.DateTimeFormat().resolvedOptions().locale]")
    facts["order"] = page.evaluate(
        "() => new Intl.DateTimeFormat().formatToParts(new Date(2026, 5, 15)).map((p) => p.type)"
    )
    page.keyboard.press("Tab")
    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(500)
    facts["radio_after_arrow"] = state(page)
    start = page.get_by_label("Start")
    start.focus()
    page.keyboard.type("06152026")
    page.wait_for_timeout(800)
    facts["after_typing_mdy"] = state(page)
    page.keyboard.press("Shift+Tab")
    facts["after_shift_tab"] = state(page)
    page.keyboard.press("Tab")
    facts["after_tab"] = state(page)
    page.keyboard.type("07042026")
    page.wait_for_timeout(800)
    facts["after_retyping"] = state(page)
    start.fill("2026-08-09")
    page.wait_for_timeout(800)
    facts["after_fill"] = state(page)
    facts["focus_outline"] = start.evaluate(
        "(e) => { e.focus(); const s = getComputedStyle(e);"
        " return [s.outlineStyle, s.outlineWidth, e.matches(':focus-visible')]; }"
    )
    page.close()
    if browser.browser_type.name == "chromium":
        context = browser.new_context()
        context.grant_permissions(["notifications"], origin=url)
        other = context.new_page()
        other.goto(url)
        facts["notification_permission"] = other.evaluate("() => Notification.permission")
        facts["sw_supported"] = other.evaluate("() => 'serviceWorker' in navigator")
        facts["shown_directly"] = other.evaluate(
            """async () => {
              try {
                const reg = await navigator.serviceWorker.register('/_rational/sw.js');
                await navigator.serviceWorker.ready;
                await reg.showNotification('direct', {tag: 't'});
                return (await reg.getNotifications()).map((n) => n.title);
              } catch (e) { return 'error: ' + e; }
            }"""
        )
        context.close()
    server.should_exit = True
    thread.join(timeout=5)
    pytest.fail("PROBE " + json.dumps(facts))
