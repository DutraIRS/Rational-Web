"""Client code that reaches the browser: elements (Ref), the page's JavaScript (browser), JavaScript
modules (npm, js_module), compiled as written; and the same names on the server."""

import shutil
import subprocess

import pytest

from rational import App, Button, Column, Page, State, Text, h
from rational.client import (
    BrowserOnlyError,
    ClientCompileError,
    ClientComponent,
    JSValue,
    Ref,
    browser,
    compile_component,
    js_module,
    new,
    npm,
)
from rational.styling.compiler import StyleCompiler
from rational.testing import TestClient

confetti = npm("canvas-confetti@1.9.3")
chart = js_module("/static/chart.js")


class Sketch(ClientComponent):
    canvas = Ref()
    saved = State("")
    width = State(0)
    names = State(factory=list)

    def hydrated(self):
        self.saved = str(browser.localStorage.getItem("note") or "")
        canvas = self.canvas.current
        if canvas is None:
            return
        ctx = canvas.getContext("2d")
        ctx.fillStyle = "red"
        ctx.lineWidth += 2
        ctx.fillRect(0, 0, 10, 10)
        self.width = int(canvas.width)
        browser.document.title = f"{self.saved} - sketch"
        browser.window["rw-sketch"] = True
        new(browser.IntersectionObserver, self.observe).observe(canvas)

    async def celebrate(self):
        lib = await confetti.load()
        lib.default(particleCount=100, spread=70)
        mod = await chart.load()
        started = new(browser.Date)
        mod.draw(self.canvas.current, started.getTime(), *self.names, color="blue")

    def observe(self, entries: JSValue):
        for entry in entries:
            if entry.isIntersecting:
                self.names.append(entry.target.id)
        self.names = [e.target.id for e in entries if e.isIntersecting] + self.names

    def render(self):
        return Column(
            h("canvas", ref=self.canvas, width=40, height=20),
            Text(self.saved),
            Button("Celebrate", on_click=self.celebrate),
        )


def compile_(cls):
    return compile_component(cls, StyleCompiler("modern"), lambda _cls: None)


def test_browser_code_compiles_to_the_javascript_it_says(tmp_path):
    module = compile_(Sketch)
    js = module.js
    assert '"data-rw-ref": "canvas"' in js  # ref=self.canvas marks the element...
    assert 'canvas = $rt.ref($c, "canvas");' in js  # ...and .current finds it in this island
    assert '$rt.str($rt.or(globalThis.localStorage.getItem("note"), () => ""))' in js  # str() makes it Python's
    assert 'ctx = canvas.getContext("2d");' in js and 'ctx.fillStyle = "red";' in js
    assert ".lineWidth = $rt.add(" in js  # an augmented assignment to a JavaScript attribute
    assert "globalThis.document.title = " in js and 'globalThis.window["rw-sketch"] = true;' in js
    assert 'lib = (await import("https://esm.sh/canvas-confetti@1.9.3"));' in js
    assert 'lib.default({"particleCount": 100, "spread": 70});' in js  # keywords are one options object
    assert 'mod = (await import($rt.url("/static/chart.js")));' in js  # the app's own file, under its root path
    assert "started = new (globalThis.Date)();" in js
    assert 'mod.draw($rt.ref($c, "canvas"), started.getTime(), ...$rt.iter($c.s.names), {"color": "blue"});' in js
    assert "new (globalThis.IntersectionObserver)(((...a) => $m_observe($c, ...a))).observe(canvas);" in js
    assert "if ($rt.truthy(entry.isIntersecting))" in js  # a for loop over a JavaScript value
    assert "e.target.id" in js  # and a comprehension over one
    assert '$rt.m($c.s.names, "append", entry.target.id)' in js  # state keeps Python's methods
    assert module.origins == ("https://esm.sh",)
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed: the syntax check needs it")
    path = tmp_path / "module.js"
    path.write_text(js, encoding="utf-8")
    check = subprocess.run([node, "--check", str(path)], capture_output=True, text=True, check=False)
    assert check.returncode == 0, check.stderr + "\n" + js


def test_on_the_server_a_ref_marks_its_element_and_has_no_current():
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Sketch()

    page = TestClient(app).open("/")
    (canvas,) = page.dom.find_all("canvas")
    assert canvas.get("data-rw-ref") == "canvas"
    assert Sketch.canvas.current is None and repr(Sketch.canvas) == "Ref('canvas')"


def test_browser_only_code_run_on_the_server_says_where_it_belongs():
    with pytest.raises(BrowserOnlyError, match=r"browser\.localStorage only exists in the browser.*hydrated\(\)"):
        _ = browser.localStorage
    assert getattr(browser, "localStorage", None) is None  # still an AttributeError for getattr and hasattr
    with pytest.raises(RuntimeError, match="only exists in the browser"):
        confetti.load()
    with pytest.raises(RuntimeError, match="only exists in the browser"):
        new(browser)


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("canvas-confetti", "exact version"),
        ("canvas-confetti@^1.9.0", "exact version"),
        ("canvas-confetti@latest", "exact version"),
        ("../evil@1.0.0", "exact version"),
    ],
)
def test_an_npm_package_needs_an_exact_version(spec, message):
    with pytest.raises(ValueError, match=message):
        npm(spec)


def test_module_addresses_are_checked():
    assert npm("@scope/pkg@2.0.0-beta.1/sub/path.js").url == "https://esm.sh/@scope/pkg@2.0.0-beta.1/sub/path.js"
    assert npm("lit@3.2.1", cdn="https://cdn.jsdelivr.net/npm/").origin == "https://cdn.jsdelivr.net"
    assert js_module("/static/x.js").origin is None
    assert js_module("https://unpkg.com/x@1.0.0/x.js").origin == "https://unpkg.com"
    for bad in ("http://cdn.example/", "https://cdn.example/?q=1", "javascript:alert(1)/"):
        with pytest.raises(ValueError, match="cdn"):
            npm("x@1.0.0", cdn=bad)
    with pytest.raises(ValueError, match="end with '/'"):
        npm("x@1.0.0", cdn="https://cdn.example")
    with pytest.raises(ValueError, match="https"):
        js_module("//evil.example/x.js")


def test_a_ref_must_be_a_class_attribute_and_ref_takes_only_refs():
    with pytest.raises(TypeError, match="class attribute"):
        h("canvas", ref=Ref())
    with pytest.raises(TypeError, match="ref= takes a Ref"):
        h("canvas", ref="canvas")


def test_the_pages_csp_allows_the_cdn_its_client_code_loads_from():
    app = App(csp=True)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Sketch()

    with TestClient(app) as client:
        response = client.http.get("/", headers={"accept": "text/html"})
    script_src = next(p for p in response.headers["content-security-policy"].split("; ") if p.startswith("script-src"))
    assert script_src == "script-src 'self' https://esm.sh"


def bare_ref(self):
    return Text(str(self.canvas))


def module_unloaded(self):
    return Text(str(confetti))


def load_with_arguments(self):
    confetti.load("x")
    return Text("x")


def new_without_constructor(self):
    new()
    return Text("x")


def js_slice(self):
    return Text(str(browser.location.href[1:]))


def splat_options(self):
    options = {"a": 1}
    browser.alert(**options)
    return Text("x")


def plain_value_attribute(self):
    return Text(self.saved.length)


@pytest.mark.parametrize(
    ("render", "message"),
    [
        (bare_ref, "self.canvas is a Ref: its element is self.canvas.current"),
        (module_unloaded, "confetti is a JavaScript module: load it first, with confetti.load()"),
        (load_with_arguments, "load() takes no arguments"),
        (new_without_constructor, "new() takes the constructor first"),
        (js_slice, "slices of JavaScript values are not supported"),
        (splat_options, "**options are not supported in a JavaScript call"),
        (plain_value_attribute, "annotate the parameter `: JSValue`"),
    ],
)
def test_misused_browser_code_is_reported_with_its_location(render, message):
    component = type("Broken", (ClientComponent,), {"canvas": Ref(), "saved": State(""), "render": render})
    with pytest.raises(ClientCompileError) as info:
        compile_(component)
    text = str(info.value)
    assert message in text, text
    assert f"in Broken.{render.__name__}" in text


def test_a_comprehension_variable_over_python_data_keeps_python_semantics():
    class Shadow(ClientComponent):
        items = State(factory=list)

        def render(self):
            entry = browser.document.body
            names = [entry.upper() for entry in self.items]  # this `entry` is a str, not the element
            return Text(f"{entry.tagName} {names}")

    js = compile_(Shadow).js
    assert '$rt.m(entry, "upper")' in js and "entry.tagName" in js
