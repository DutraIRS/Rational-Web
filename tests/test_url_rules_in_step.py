"""The URL rules exist twice: in Python for what the server renders, in islands.js for what client components
render in the browser. The same URL must get the same answer from both."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from rational.rendering.nodes import UnsafeMarkupError, check_url, with_base

ISLANDS = Path(__file__).resolve().parent.parent / "src" / "rational" / "static" / "islands.js"

URLS = [
    "/about",
    "about",
    "#top",
    "?page=2",
    "https://example.com/a?b=c",
    "//cdn.example.com/x.js",
    "mailto:someone@example.com",
    "javascript:alert(1)",
    "JavaScript:alert(1)",
    " javascript:alert(1)",
    "java\tscript:alert(1)",
    "java\nscript:alert(1)",
    "java\x00script:alert(1)",
    "\x01javascript:alert(1)",
    "javascript\x7f:alert(1)",
    "vbscript:msgbox(1)",
    "data:text/html,<script>alert(1)</script>",
    "DATA:text/html;base64,PHNjcmlwdD4=",
    "data:image/png;base64,iVBORw0KGgo=",
    "data:image/svg+xml,<svg onload=alert(1)>",
    "Data:Image/SVG+xml,<svg>",
    " data:image/gif;base64,R0lGOD",
    "/my-repo",
    "/my-repo/about",
    "/my-repository",
    "javascript&colon;alert(1)",  # an entity is not decoded in a URL attribute set from JavaScript: harmless text
]


def python_answers(base):
    answers = []
    for value in URLS:
        try:
            check_url(value)
        except UnsafeMarkupError:
            answers.append(["unsafe", None])
        else:
            answers.append(["ok", with_base(value, base)])
    return answers


def javascript_answers(base):
    source = ISLANDS.read_text(encoding="utf-8")
    match = re.search(r"\n  function url\(v\) \{\n.*?\n  \}\n", source, re.DOTALL)
    assert match, "islands.js no longer has its url() function where this test looks for it"
    script = (
        "const str = String, repr = JSON.stringify, error = (kind, message) => new Error(kind + ': ' + message);\n"
        f"const R = {{ _base: {json.dumps(base)} }};\n"
        f"{match.group(0)}\n"
        "const urls = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        "console.log(JSON.stringify(urls.map((u) => { try { return ['ok', url(u)]; } "
        "catch (e) { return ['unsafe', null]; } })));\n"
    )
    done = subprocess.run(
        ["node", "-e", script], input=json.dumps(URLS), capture_output=True, text=True, encoding="utf-8", check=True
    )
    return json.loads(done.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js to run islands.js")
@pytest.mark.parametrize("base", ["", "/my-repo"])
def test_python_and_javascript_agree_on_every_url(base):
    python, javascript = python_answers(base), javascript_answers(base)
    differ = [(url, p, j) for url, p, j in zip(URLS, python, javascript, strict=True) if p != j]
    assert differ == []
