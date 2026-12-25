"""Smoke tests for framework behavior at the declared dependency floor."""

import re
import tomllib
from pathlib import Path

import pytest

from rational import App, Page, Text

ROOT = Path(__file__).parent.parent


def test_page_route_registration_does_not_infer_a_response_model():
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Text("ready")

    assert app.fastapi.routes[-1].path == "/"


def test_ci_tests_the_oldest_versions_we_allow():
    workflow = ROOT / ".github/workflows/ci.yml"
    if not workflow.exists():
        pytest.skip("not in the source distribution")
    job = workflow.read_text(encoding="utf-8").partition("minimum-dependencies:")[2].partition("\n\n")[0]
    tested = dict(re.findall(r'"([a-z0-9]+)==([\d.]+)"', job))
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    declared = [*project["dependencies"], *project["optional-dependencies"]["crypto"]]
    declared += project["optional-dependencies"]["testing"]
    assert tested == dict(re.fullmatch(r"([a-z0-9]+)>=([\d.]+)", entry).groups() for entry in declared)
