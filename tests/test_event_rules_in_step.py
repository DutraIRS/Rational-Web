"""The events are listed in Python, for what handlers may ask for, and in the browser's two scripts, for what is
sent. A name in one list and not in the others is an event that never arrives, or arrives without its data."""

import re
from pathlib import Path

import pytest

from rational.eventdata import DATA_FOR_EVENT
from rational.rendering.nodes import EVENT_NAMES, HIGH_FREQUENCY_EVENTS

STATIC = Path(__file__).resolve().parent.parent / "src" / "rational" / "static"


def block(script, start):
    """The text of the object or set that ``start`` opens in ``script``."""
    text = (STATIC / script).read_text(encoding="utf-8")
    begin = text.index(start) + len(start)
    return text[begin : text.index("}" if start.endswith("{") else "]", begin)]


def keys(script, start):
    return set(re.findall(r"(\w+):", block(script, start)))


def values(script, start):
    return set(re.findall(r'"(\w+)"', block(script, start)))


def test_the_browser_listens_to_every_event():
    heard = values("runtime.js", "const DOM_EVENTS = {") | values("runtime.js", "const EXACT_EVENTS = {")
    # Enter and hover are made from other events, and the last three come from their own controls
    assert heard | {"enter", "hover", "upload", "passkey", "subscribe"} == EVENT_NAMES


def test_the_browser_sends_the_data_a_handler_may_ask_for():
    assert keys("runtime.js", "const DATA_OF = {") == set(DATA_FOR_EVENT)


def test_the_same_events_are_throttled():
    assert keys("runtime.js", "const STREAM_MS = {") == HIGH_FREQUENCY_EVENTS


@pytest.mark.parametrize("name", sorted(values("islands.js", "const DATA_EVENTS = new Set([")))
def test_client_components_get_data_only_for_events_that_have_it(name):
    assert name in DATA_FOR_EVENT
