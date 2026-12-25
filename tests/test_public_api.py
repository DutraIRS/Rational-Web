"""The public names and their arguments change on purpose only, and a retired name says what to use instead."""

import importlib.util
import subprocess
import sys
import types
import warnings
from pathlib import Path

import pytest

from rational._deprecation import deprecated, renamed_arguments, renamed_names

SCRIPT = Path(__file__).parent.parent / "scripts" / "public_api.py"


@pytest.fixture(scope="module")
def api():
    spec = importlib.util.spec_from_file_location("public_api", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_public_api_is_the_recorded_one(api):
    recorded = api.RECORD.read_text(encoding="utf-8").splitlines()
    run = subprocess.run(
        [sys.executable, SCRIPT], capture_output=True, encoding="utf-8", check=True
    )  # no test's patches
    now = run.stdout.splitlines()
    gone, new = sorted(set(recorded) - set(now)), sorted(set(now) - set(recorded))
    assert not gone and not new, (
        "The public API changed.\n  - " + "\n  - ".join(gone) + "\n  + " + "\n  + ".join(new) + "\n"
        "If that is on purpose, follow docs/stability.rst and run: python scripts/public_api.py --write"
    )


def test_every_exported_name_is_in_the_api_reference(api):
    assert api.undocumented() == []


def test_the_reference_shows_only_what_it_lists(api):
    options = next(
        line for line in (api.ROOT / "docs" / "conf.py").read_text("utf-8").splitlines() if "autodoc_default" in line
    )
    assert '"members"' not in options  # Sphinx would show every method of a class, also where api.rst names a few


def test_methods_that_the_reference_leaves_out_are_no_promise(api, tmp_path, monkeypatch):
    page = tmp_path / "api.rst"
    page.write_text(
        ".. automodule:: rational.pwa\n   :members: Icon\n   :exclude-members: other,\n      as_json\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(api, "REFERENCE", page)
    assert [line.partition("(")[0] for line in api._reference()] == ["rational.pwa.Icon"]


def test_the_record_shows_arguments_and_their_defaults(api):
    def example(self, a, /, b=1, *, c, d=object(), **rest): ...  # noqa: B008

    assert api.arguments(example, bound=True) == "(a, b=1, *, c, d=..., **rest)"
    assert api.arguments(lambda cls, *more, key=None: None) == "(cls, *more, key=None)"


# -- retiring a name --------------------------------------------------------------------------------------------


def test_a_deprecated_function_still_works_and_names_its_replacement():
    @deprecated("Column()", since="1.2")
    def VStack(*children, gap=1):
        """A column."""
        return children, gap

    with pytest.warns(
        DeprecationWarning, match=r"VStack\(\) is deprecated since Rational Web 1\.2; use Column\(\)"
    ) as seen:
        assert VStack("a", gap=2) == (("a",), 2)
    assert seen[0].filename == __file__  # the line to change, not one of the framework's
    assert VStack.__doc__ == "A column.\n\nDeprecated since 1.2: use Column()."


def test_a_renamed_argument_still_works_under_its_old_name():
    @renamed_arguments({"colour": "color"}, since="1.2")
    def badge(text, *, color=None):
        return text, color

    with pytest.warns(DeprecationWarning, match=r"badge\(colour=\.\.\.\) is deprecated .* use color=") as seen:
        assert badge("new", colour="red") == ("new", "red")
    assert seen[0].filename == __file__
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert badge("new", color="red") == ("new", "red")
    with pytest.raises(TypeError, match="both color= and its old name colour="):
        badge("new", color="red", colour="blue")


def test_a_renamed_name_is_still_found_in_its_module(monkeypatch):
    module = types.ModuleType("shop")
    module.Modal = object()
    module.__getattr__ = renamed_names("shop", {"Dialog": "Modal"}, since="1.2")
    monkeypatch.setitem(sys.modules, "shop", module)
    with pytest.warns(DeprecationWarning, match=r"shop\.Dialog is deprecated .* use shop\.Modal") as seen:
        assert module.Dialog is module.Modal
    assert seen[0].filename == __file__
    with pytest.raises(AttributeError, match="no attribute 'Other'"):
        module.Other  # noqa: B018
