"""Sphinx directives that show what Rational code looks like, as the page it makes.

``.. live::`` runs the code under it while the docs are built and shows the page in a frame, above the code. So a
preview is never out of date, and an example that fails stops the build. What is shown is the value of the last line
or, when the code makes an ``app``, its home page. With a file as argument, the code comes from there and is not
printed.

``.. live-index::`` is a grid of small pictures: the first preview of each section of the page, with a link to it.

A preview has no server. What runs in the browser works (tabs, menus, dialogs, client components); an event for the
server does nothing.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote

from docutils import nodes
from docutils.parsers.rst import directives
from sphinx.application import Sphinx
from sphinx.util.docutils import SphinxDirective
from sphinx.util.osutil import relative_uri

import rational
from rational import App, LocalStorage, Main, Page, Style
from rational.styling.theme import PRESETS
from rational.testing import TestClient

FOLDER = "_live"  # of the built site: the previews, the themes they can have, and the browser runtime
ANY = "any"  # the reader chooses the theme
MODULE = "live_example"
SERVER_KEYS = ("page", "csrf", "stream", "ws")  # what the runtime needs to talk to a server
MANIFEST = re.compile(r'(?<=<script type="application/json" id="rw-manifest">).*?(?=</script>)', re.DOTALL)
THEME_HREF = re.compile(r'(?<=href=")/_rational/theme\.css[^"]*')


# code to page


def make_app(code: str, filename: str) -> tuple[App, bool]:
    """The app that ``code`` makes, and whether it is the code's own or one made to show its last line."""
    tree = ast.parse(code, filename)
    last = tree.body.pop() if isinstance(tree.body[-1], ast.Expr) else None
    module = sys.modules[MODULE] = ModuleType(MODULE)  # registered, because annotations are looked up there
    module.__dict__.update({name: getattr(rational, name) for name in rational.__all__}, __file__=filename)
    exec(compile(tree, filename, "exec"), module.__dict__)
    if last is None:
        return module.app, True
    expression = compile(ast.Expression(last.value), filename, "eval")
    app = App(storage=LocalStorage("uploads"))  # a FileInput asks for one; nothing is ever kept in it

    @app.page("/")
    class Example(Page):
        def render(self):
            return Main(eval(expression, module.__dict__), style=Style(padding="lg"))

    return app, False


def make_page(code: str, filename: str, theme: str | None, mode: str | None) -> tuple[str, dict[str, str]]:
    """The HTML of a preview, and the files that only it needs, by their path in ``FOLDER``."""
    app, own = make_app(code, filename)
    response = TestClient(app).http.get("/")
    response.raise_for_status()
    files = {module.path.lstrip("/"): module.js for module in app.client_modules}
    if theme is None and own:
        sheet = f"themes/{digest(app.theme_css)}.css"
        files[sheet] = app.theme_css
    else:
        sheet = f"themes/{'modern' if theme in (None, ANY) else theme}.css"
    choices = [name for name, free in (("theme", theme == ANY or not (theme or own)), ("mode", mode is None)) if free]
    head = (
        "<style>body{min-height:0}</style>"  # the frame is as tall as the page, not the other way round
        f'<script src="../_static/live-frame.js" data-follows="{" ".join(choices)}"></script></head>'
    )
    html = THEME_HREF.sub(sheet, response.text).replace('"/_rational/', '"_rational/').replace("</head>", head, 1)
    if mode is not None:
        html = html.replace("<html", f'<html data-theme="{mode}"', 1)
    return MANIFEST.sub(without_server, html), files


def without_server(manifest: re.Match[str]) -> str:
    """The page's manifest without its server: the runtime then drops the events that were meant for it."""
    return json.dumps({key: value for key, value in json.loads(manifest[0]).items() if key not in SERVER_KEYS})


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


# directives


class live(nodes.General, nodes.Element):  # noqa: N801 (docutils names nodes like this)
    """A preview: its ``html``, the ``files`` it needs, and how to show it."""


class live_index(nodes.General, nodes.Element):  # noqa: N801
    """The grid of the page's previews."""


def one_of(*values: str) -> Any:
    return lambda argument: directives.choice(argument, values)


class Live(SphinxDirective):
    """``theme`` and ``mode`` fix what the reader can choose otherwise; ``width`` and ``height`` are in pixels.

    ``click`` is the CSS selector of what the picture in a ``live-index`` shows open, such as a menu's button.
    """

    has_content = True
    optional_arguments = 1
    option_spec = {  # noqa: RUF012
        "theme": one_of(ANY, *PRESETS),
        "mode": one_of("light", "dark"),
        "width": directives.positive_int,
        "height": directives.positive_int,
        "click": directives.unchanged_required,
    }

    def run(self) -> list[nodes.Node]:
        self.env.note_dependency(__file__)
        if self.arguments:
            name, filename = self.env.relfn2path(self.arguments[0])
            self.env.note_dependency(name)
            code = Path(filename).read_text("utf-8")
        else:
            filename, code = self.get_source_info()[0], "\n".join(self.content)
        theme, mode = self.options.get("theme"), self.options.get("mode")
        try:
            html, files = make_page(code, filename, theme, mode)
        except Exception as error:
            raise self.error(f"this example does not run: {error!r}") from error
        preview = live(
            html=html,
            files=files,
            fixed=", ".join(filter(None, (theme if theme != ANY else None, mode))),
            menu='data-follows="theme' in html,
            width=self.options.get("width"),
            height=self.options.get("height"),
            click=self.options.get("click", ""),
            number=self.env.new_serialno("live") + 1,
        )
        if self.arguments:
            return [preview]
        block = nodes.literal_block(code, code, language="python")
        self.set_source_info(block)
        return [preview, block]


class LiveIndex(SphinxDirective):
    def run(self) -> list[nodes.Node]:
        return [live_index()]


# HTML


def section_of(node: nodes.Node) -> nodes.Element:
    while not isinstance(node, nodes.section):
        node = node.parent
    return node


def frame(translator: Any, node: live, title: str, attributes: str = "", fragment: str = "") -> str:
    """The ``<iframe>`` of a preview, whose files are written here."""
    builder = translator.builder
    page = f"{digest(node['html'])}.html"
    for name, text in {**node["files"], page: node["html"]}.items():
        write(Path(builder.outdir, FOLDER, name), text)
    src = relative_uri(builder.get_target_uri(builder.current_docname), f"{FOLDER}/{page}") + fragment
    return f'<iframe src="{src}" title="{translator.attval(title)}" loading="lazy"{attributes}></iframe>'


def visit_live(translator: Any, node: live) -> None:
    title = section_of(node).next_node(nodes.title).astext()
    bar = f"<figcaption>Theme: {node['fixed']}</figcaption>" if node["fixed"] else ""
    if node["menu"]:
        options = "".join(f"<option>{name}</option>" for name in PRESETS)
        bar = f'<label hidden>Theme <select autocomplete="off">{options}</select></label>'
    width = f' style="max-width:{node["width"]}px"' if node["width"] else ""
    height = f' height="{node["height"]}"' if node["height"] else ""
    preview = frame(translator, node, f"{title}: preview {node['number']}", height)
    translator.body.append(f'<figure class="live"{width}>{bar}{preview}</figure>\n')
    raise nodes.SkipNode


def visit_live_index(translator: Any, node: live_index) -> None:
    items = []
    for section in node.document.findall(nodes.section):
        preview = next((found for found in section.findall(live) if section_of(found) is section), None)
        if preview is not None:
            title = section.next_node(nodes.title).astext()
            click = f"#{quote(preview['click'])}" if preview["click"] else ""
            picture = frame(translator, preview, title, ' tabindex="-1"', click)
            link = f'<a href="#{section["ids"][0]}">{translator.encode(title)}</a>'
            items.append(f"<li><div inert>{picture}</div>{link}</li>")
    translator.body.append(f'<ul class="live-index">{"".join(items)}</ul>\n')
    raise nodes.SkipNode


def skip(_translator: Any, _node: nodes.Node) -> None:
    raise nodes.SkipNode


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8", newline="")


def write_shared_files(sphinx: Sphinx, error: Exception | None) -> None:
    """The files that all previews use: every theme and the browser runtime."""
    if error is not None or sphinx.builder.format != "html":
        return
    app, folder = App(), Path(sphinx.outdir, FOLDER)
    for name, theme in PRESETS.items():
        write(folder / "themes" / f"{name}.css", theme.css())
    write(folder / "_rational" / "runtime.js", app.runtime_js)
    write(folder / "_rational" / "islands.js", app.islands_js)


def setup(sphinx: Sphinx) -> dict[str, bool]:
    others = {builder: (skip, None) for builder in ("latex", "text", "man", "texinfo")}
    sphinx.add_node(live, html=(visit_live, None), **others)
    sphinx.add_node(live_index, html=(visit_live_index, None), **others)
    sphinx.add_directive("live", Live)
    sphinx.add_directive("live-index", LiveIndex)
    sphinx.add_css_file("live.css")
    sphinx.add_js_file("live.js", loading_method="defer")
    sphinx.connect("build-finished", write_shared_files)
    return {"parallel_read_safe": True, "parallel_write_safe": True}
