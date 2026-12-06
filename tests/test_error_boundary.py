"""ErrorBoundary: a part of the page that fails to render shows a fallback, and the rest of the page stays."""

import logging

import pytest

from rational import App, Button, Component, ErrorBoundary, NotFound, Page, State, Text
from rational.testing import TestClient


class Broken(Component):
    def render(self):
        raise RuntimeError("the chart's data is missing")


class Toggle(Component):
    """Renders until its button is pressed, then fails as it renders again."""

    broken = State(False)

    def render(self):
        if self.broken:
            raise RuntimeError("broke on the second render")
        return Button("Break it", on_click=self.press)

    def press(self):
        self.broken = True


def open_page(content, **app_options):
    app = App(**app_options)

    @app.page("/")
    class Home(Page):
        def render(self):
            return [Text("Header"), content(), Text("Footer")]

    return TestClient(app).open("/")


def test_a_child_that_fails_shows_the_fallback_and_the_rest_of_the_page_renders(caplog):
    with caplog.at_level(logging.ERROR, logger="rational"):
        page = open_page(lambda: ErrorBoundary(Broken(), fallback=Text("The chart is unavailable.")))
    assert page.status_code == 200
    assert "Header" in page.text and "Footer" in page.text and "The chart is unavailable." in page.text
    (record,) = [r for r in caplog.records if "caught an error" in r.getMessage()]
    assert "while rendering Broken" in "".join(record.exc_info[1].__notes__)


def test_the_default_fallback_says_so_and_shows_the_error_only_in_debug_mode():
    page = open_page(lambda: ErrorBoundary(Broken()), debug=False)
    (alert,) = page.dom.find_all(role="alert")
    assert alert.text == "This part of the page could not be shown."
    assert "data is missing" not in page.html  # nothing about the code leaks to visitors
    debug = open_page(lambda: ErrorBoundary(Broken()), debug=True)
    assert "RuntimeError: the chart's data is missing" in debug.dom.find_all(role="alert")[0].text


def test_a_child_that_fails_as_it_renders_again_is_replaced_by_the_fallback():
    page = open_page(lambda: ErrorBoundary(Toggle(), fallback=Text("Gone wrong")))
    assert "Break it" in page.text
    page.click("Break it")
    assert "Gone wrong" in page.text and "Break it" not in page.text
    assert "Header" in page.text and "Footer" in page.text


def test_retry_after_a_later_failure_starts_the_child_over():
    page = open_page(lambda: ErrorBoundary(Toggle(), fallback=lambda error, retry: Button("Retry", on_click=retry)))
    page.click("Break it")
    page.click("Retry")
    assert "Break it" in page.text  # fresh state: not broken any more
    page.click("Break it")
    assert "Retry" in page.text


def test_retry_renders_the_children_again():
    attempts = []

    class Flaky(Component):
        def render(self):
            attempts.append(1)
            if len(attempts) == 1:
                raise RuntimeError("not yet")
            return Text("Loaded")

    page = open_page(
        lambda: ErrorBoundary(Flaky(), fallback=lambda error, retry: Button(f"Retry ({error})", on_click=retry))
    )
    assert "Retry (not yet)" in page.text
    page.click("Retry")
    assert "Loaded" in page.text and "Retry" not in page.text


def test_the_nearest_boundary_catches():
    page = open_page(
        lambda: ErrorBoundary(
            Text("Outer content"),
            ErrorBoundary(Broken(), fallback=Text("Inner fallback")),
            fallback=Text("Outer fallback"),
        )
    )
    assert "Outer content" in page.text and "Inner fallback" in page.text and "Outer fallback" not in page.text


def test_a_fallback_that_fails_goes_to_the_next_boundary():
    def broken_fallback(error, retry):
        raise RuntimeError("the fallback fails too")

    page = open_page(
        lambda: ErrorBoundary(ErrorBoundary(Broken(), fallback=broken_fallback), fallback=Text("Outer fallback"))
    )
    assert "Outer fallback" in page.text


def test_not_found_and_redirects_pass_through():
    class Missing(Component):
        def render(self):
            raise NotFound("no such report")

    page = open_page(lambda: ErrorBoundary(Missing(), fallback=Text("fallback")))
    assert page.status_code == 404 and "fallback" not in page.text


def test_on_error_hears_the_error_and_its_own_failure_is_only_logged(caplog):
    heard = []

    async def report(error):
        heard.append(str(error))

    open_page(lambda: ErrorBoundary(Broken(), on_error=report))
    assert heard == ["the chart's data is missing"]

    def broken_report(error):
        raise ValueError("the reporter is down")

    with caplog.at_level(logging.ERROR, logger="rational"):
        page = open_page(lambda: ErrorBoundary(Broken(), on_error=broken_report))
    assert "could not be shown" in page.text
    assert any("error in ErrorBoundary.on_error" in r.getMessage() for r in caplog.records)


def test_children_mounted_before_the_failure_are_unmounted():
    unmounted = []

    class Before(Component):
        def render(self):
            return Text("before")

        def unmount(self):
            unmounted.append("before")

    page = open_page(lambda: ErrorBoundary(Before(), Broken(), fallback=Text("fallback")))
    assert unmounted == ["before"] and "before" not in page.text


def test_without_a_boundary_a_render_error_is_still_an_error():
    with pytest.raises(RuntimeError, match="data is missing"):
        open_page(Broken)
