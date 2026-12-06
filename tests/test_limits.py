"""The building blocks of the framework's limits."""

import time

from rational.limits import Limits, TokenBucket


def test_a_token_bucket_allows_a_burst_then_refills_at_its_rate(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    bucket = TokenBucket()
    assert [bucket.take(3, 1.0) for _ in range(4)] == [True, True, True, False]
    now[0] += 1.0  # one token back
    assert bucket.take(3, 1.0) and not bucket.take(3, 1.0)
    now[0] += 60.0  # never more than the burst
    assert [bucket.take(3, 1.0) for _ in range(4)] == [True, True, True, False]
    assert bucket.take(5, 1.0) is False  # a larger burst does not refill at once


def test_the_new_visitor_limit_is_parsed_once():
    limits = Limits(new_visitor_pages="60/minute")
    assert limits.new_visitor_limit is limits.new_visitor_limit
    assert Limits(new_visitor_pages=None).new_visitor_limit is None
