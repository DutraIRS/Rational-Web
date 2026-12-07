"""Settings every test shares."""

import pytest

from rational.bots import Limiter


@pytest.fixture(autouse=True)
def _rate_limit_windows_stay_put(monkeypatch):
    """Rate limits count in fixed windows (a minute, an hour...). On the real clock, a test that ran across the
    start of one would see its count start again, and a call it expects to be refused would get through. The
    limiters' clock stays 30 seconds into a minute, an hour and a day instead; a test may set its own."""
    monkeypatch.setattr(Limiter, "now", staticmethod(lambda: 1_800_000_030.0))
