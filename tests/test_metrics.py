"""Prometheus metrics: the text format, the token, the labels, and what the app counts."""

import logging
import math
import re
import secrets

import pytest
from starlette.testclient import TestClient as StarletteClient

from rational import App, Button, Column, Component, Limits, Metrics, Page, State, Text
from rational import metrics as metrics_module
from rational.bots import limit
from rational.jobs import Jobs
from rational.testing import TestClient

# -- a strict reader of the text exposition format (version 0.0.4), to check what we write ----------------

SAMPLE = re.compile(r"(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(?P<labels>.*)\})? (?P<value>\S+)\Z")
LABEL = re.compile(r'\s*(?P<key>[a-zA-Z_][a-zA-Z0-9_]*)="(?P<value>(?:[^"\\\n]|\\[\\"n])*)"\s*(?:,|\Z)')


def unescape(text):
    return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) == "n" else m.group(1), text)


def parse_labels(text):
    labels, position = {}, 0
    while position < len(text):
        match = LABEL.match(text, position)
        assert match, f"bad labels: {text!r} at {position}"
        assert match["key"] not in labels
        labels[match["key"]] = unescape(match["value"])
        position = match.end()
    return labels


def parse_value(text):
    return {"+Inf": math.inf, "-Inf": -math.inf, "NaN": math.nan}.get(text) or float(text)


def parse(text):
    """``{family: {"help", "type", "samples": [(name, labels, value)]}}``; fails on anything the format forbids."""
    assert text.endswith("\n") and "\r" not in text
    families, current = {}, None
    for line in text.split("\n")[:-1]:
        assert line, "blank lines are allowed but we write none"
        if line.startswith("# HELP "):
            name, _, help_text = line[7:].partition(" ")
            assert re.fullmatch(r"(?:[^\\]|\\[\\n])*", help_text), f"bad escape in {help_text!r}"
            families[name] = current = {"help": unescape(help_text), "type": None, "samples": []}
        elif line.startswith("# TYPE "):
            name, _, kind = line[7:].partition(" ")
            assert families[name]["type"] is None
            assert kind in ("counter", "gauge", "histogram", "summary", "untyped")
            families[name]["type"] = kind
        else:
            match = SAMPLE.match(line)
            assert match, f"not a sample: {line!r}"
            name = match["name"]
            assert current is not None and current["type"], "a sample before its TYPE line"
            family = name.removesuffix("_bucket").removesuffix("_sum").removesuffix("_count")
            assert name in families or family in families
            current["samples"].append((name, parse_labels(match["labels"] or ""), parse_value(match["value"])))
    return families


def samples(text, name):
    return [(labels, value) for family in parse(text).values() for n, labels, value in family["samples"] if n == name]


def sample(text, name, **labels):
    found = [v for lab, v in samples(text, name) if lab == labels]
    return found[0] if found else None


# -- the format ---------------------------------------------------------------------------------------


def test_label_values_and_help_text_are_escaped_and_read_back_exactly():
    metrics = Metrics()
    nasty = [
        "back\\slash",
        'a "quoted" word',
        "two\nlines",
        'all \\ " \n together',
        "braces {} and, commas=",
        "naïve ☃",
        "\\n",
    ]
    counter = metrics.counter("things_total", 'Help with a \\ backslash, a "quote" and\na new line.', labels=("value",))
    for value in nasty:
        counter.inc(value=value)

    families = parse(metrics.render())

    assert families["things_total"]["help"] == 'Help with a \\ backslash, a "quote" and\na new line.'
    assert families["things_total"]["type"] == "counter"
    read = {labels["value"]: v for _, labels, v in families["things_total"]["samples"]}
    assert read == dict.fromkeys(nasty, 1.0)
    assert "\n" not in re.sub(r"\\n", "", "".join(metrics.render().split("\n")[:2]))  # one HELP line


def test_a_value_that_is_not_valid_text_cannot_break_the_output():
    metrics = Metrics()
    counter = metrics.counter("odd_total", "Odd.", labels=("v",))
    counter.inc(v="lone surrogate \ud800 here")

    metrics.render().encode("utf-8")  # does not raise
    assert len(samples(metrics.render(), "odd_total")) == 1


def test_histograms_have_cumulative_buckets_an_inf_bucket_a_sum_and_a_count():
    metrics = Metrics()
    hist = metrics.histogram("work_seconds", "Work.", labels=("kind",), buckets=(0.1, 1, 10))
    for seconds in (0.05, 0.1, 0.5, 5, 50):
        hist.observe(seconds, kind="a")
    hist.observe(0.2, kind="b")

    text = metrics.render()

    buckets = [(lab["le"], v) for lab, v in samples(text, "work_seconds_bucket") if lab["kind"] == "a"]
    assert buckets == [("0.1", 2.0), ("1.0", 3.0), ("10.0", 4.0), ("+Inf", 5.0)]  # cumulative, `<=` and +Inf last
    assert sample(text, "work_seconds_count", kind="a") == 5
    assert sample(text, "work_seconds_sum", kind="a") == pytest.approx(55.65)
    assert sample(text, "work_seconds_bucket", kind="b", le="+Inf") == 1 == sample(text, "work_seconds_count", kind="b")
    assert parse(text)["work_seconds"]["type"] == "histogram"


def test_histogram_arguments_are_checked():
    metrics = Metrics()
    with pytest.raises(ValueError, match="increasing"):
        metrics.histogram("a_seconds", "A.", buckets=(1, 0.5))
    with pytest.raises(ValueError, match="own label"):
        metrics.histogram("b_seconds", "B.", labels=("le",))
    hist = metrics.histogram("c_seconds", "C.", buckets=(1, math.inf))  # +Inf is always there: no duplicate
    with pytest.raises(ValueError, match="NaN"):
        hist.observe(math.nan)
    hist.observe(math.inf)
    assert sample(metrics.render(), "c_seconds_bucket", le="+Inf") == 1


def test_values_are_written_the_way_prometheus_reads_them():
    metrics = Metrics()
    gauge = metrics.gauge("g", "G.", labels=("k",))
    for key, value in {
        "inf": math.inf,
        "ninf": -math.inf,
        "nan": math.nan,
        "small": 1e-7,
        "big": 2.5e20,
        "int": 3.0,
    }.items():
        gauge.set(value, k=key)

    text = metrics.render()

    assert 'g{k="inf"} +Inf' in text and 'g{k="ninf"} -Inf' in text and 'g{k="nan"} NaN' in text
    assert math.isnan(sample(text, "g", k="nan"))
    assert sample(text, "g", k="small") == 1e-7 and sample(text, "g", k="big") == 2.5e20
    assert 'g{k="int"} 3\n' in text


def test_counters_gauges_and_labels_are_validated():
    metrics = Metrics()
    counter = metrics.counter("jobs_total", "Jobs.", labels=("state",))
    with pytest.raises(ValueError, match="only goes up"):
        counter.inc(-1, state="x")
    with pytest.raises(ValueError, match="takes the labels"):
        counter.inc()
    with pytest.raises(ValueError, match="takes the labels"):
        counter.inc(state="x", extra="y")
    for bad in ("1abc", "has space", "", "dash-ed"):
        with pytest.raises(ValueError, match="metric name"):
            metrics.counter(bad, "Bad.")
    for bad in ("1a", "__x", "a-b"):
        with pytest.raises(ValueError, match="label name"):
            metrics.counter("ok_total", "Bad.", labels=(bad,))
    with pytest.raises(ValueError, match="distinct"):
        metrics.counter("ok_total", "Bad.", labels=("a", "a"))
    gauge = metrics.gauge("depth", "Depth.")
    gauge.set(5)
    gauge.inc(2)
    gauge.dec()
    assert gauge.value() == 6
    counter.inc(2.5, state="a")
    assert counter.value(state="a") == 2.5 and counter.value(state="never") == 0


def test_a_label_may_be_called_amount_or_value():
    metrics = Metrics()
    counter = metrics.counter("sized_total", "Sized.", labels=("amount",))
    counter.inc(2, amount="large")
    assert sample(metrics.render(), "sized_total", amount="large") == 2


def test_asking_again_for_the_same_metric_returns_it_and_a_clash_is_refused():
    metrics = Metrics()
    first = metrics.counter("x_total", "X.", labels=("a",))
    assert metrics.counter("x_total", "X.", labels=("a",)) is first
    with pytest.raises(ValueError, match="already exists"):
        metrics.gauge("x_total", "X.", labels=("a",))
    with pytest.raises(ValueError, match="already exists"):
        metrics.counter("x_total", "X.", labels=("b",))
    metrics.histogram("h_seconds", "H.", buckets=(1, 2))
    with pytest.raises(ValueError, match="already exists"):
        metrics.histogram("h_seconds", "H.", buckets=(1, 3))


def test_a_label_with_too_many_values_stops_growing_and_says_so_once(caplog):
    metrics = Metrics()
    counter = metrics.counter("seen_total", "Seen.", labels=("who",), max_series=5)
    caplog.set_level(logging.WARNING, logger="rational")

    for n in range(100):
        counter.inc(who=f"visitor-{n}")
    counter.inc(who="visitor-0")  # a series that exists still counts

    assert len(samples(metrics.render(), "seen_total")) == 5
    assert counter.value(who="visitor-0") == 2
    assert len([r for r in caplog.records if "seen_total" in r.getMessage()]) == 1


def test_a_gauge_can_be_read_when_it_is_scraped():
    metrics = Metrics()
    plain = metrics.gauge("queue_depth", "Depth.")
    labelled = metrics.gauge("pools", "Pools.", labels=("pool",))
    pairs = metrics.gauge("pairs", "Pairs.", labels=("a", "b"))
    depth = [3]
    plain.set_function(lambda: depth[0])
    labelled.set_function(lambda: {"main": 1, "new": 2})
    pairs.set_function(lambda: {("x", "y"): 7})

    text = metrics.render()
    depth[0] = 4

    assert sample(text, "queue_depth") == 3 and sample(metrics.render(), "queue_depth") == 4
    assert sample(text, "pools", pool="new") == 2 and sample(text, "pairs", a="x", b="y") == 7


def test_a_broken_gauge_does_not_hide_the_other_metrics(caplog):
    metrics = Metrics()
    metrics.counter("fine_total", "Fine.").inc()
    metrics.gauge("broken", "Broken.").set_function(lambda: 1 / 0)
    metrics.gauge("wrong_keys", "Wrong.", labels=("a",)).set_function(lambda: {("x", "y"): 1})

    text = metrics.render()

    assert sample(text, "fine_total") == 1
    assert "broken" not in text and "wrong_keys" not in text  # neither writes a half-made family
    assert len([r for r in caplog.records if "could not read the gauge" in r.getMessage()]) == 2


def test_the_whole_output_of_an_app_parses():
    app = make_app()
    client = TestClient(app).http
    client.get("/")
    client.get("/users/1")
    client.get("/missing")

    families = parse(client.get("/metrics").text)

    assert families["rational_http_requests_total"]["type"] == "counter"
    assert families["rational_http_request_duration_seconds"]["type"] == "histogram"
    assert families["rational_page_views"]["type"] == "gauge"


# -- the route and its token ---------------------------------------------------------------------------


class Clicker(Component):
    count = State(0)

    def go(self):
        self.count += 1

    @limit("1/minute", per="session")
    def limited(self):
        pass

    def render(self):
        return Column(Button(f"Count: {self.count}", on_click=self.go), Button("Limited", on_click=self.limited))


def make_app(**options):
    app = App(debug=False, **options)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Clicker()

    @app.page("/users/{user_id}")
    class User(Page):
        user_id: int

        def render(self):
            return Text(f"user #{self.user_id}")

    Metrics(app)
    return app


def scrape(app, **headers):
    return TestClient(app).http.get("/metrics", headers=headers)


def test_the_route_answers_in_the_text_format_without_a_session_or_cookie():
    app = make_app()
    response = scrape(app)

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; version=0.0.4; charset=utf-8"
    assert response.headers["cache-control"] == "no-store"
    assert "set-cookie" not in response.headers
    assert len(app.sessions._new) == 0 and len(app.sessions._store) == 0


def test_metrics_are_off_unless_asked_for():
    app = App()

    assert app.metrics is None
    assert TestClient(app).http.get("/metrics").status_code == 404


def test_the_token_is_required_when_one_is_set():
    app = make_app()
    app.metrics._token = "s3cret-token"
    client = TestClient(app).http

    missing = client.get("/metrics")
    assert missing.status_code == 401
    assert missing.headers["www-authenticate"] == "Bearer"
    assert "rational_" not in missing.text
    for header in (
        "Bearer wrong",
        "Bearer s3cret-toke",
        "Bearer s3cret-token2",
        "s3cret-token",
        "Basic s3cret-token",
        "Bearer",
        "Bearer ",
    ):
        assert client.get("/metrics", headers={"authorization": header}).status_code == 401, header
    # Not text: a tampered header must be a refusal, never a server error.
    assert client.get("/metrics", headers={"authorization": "Bearer naïve".encode()}).status_code == 401
    ok = client.get("/metrics", headers={"authorization": "Bearer s3cret-token"})
    assert ok.status_code == 200 and "rational_http_requests_total" in ok.text
    assert (
        client.get("/metrics", headers={"authorization": "bearer s3cret-token"}).status_code == 200
    )  # scheme: any case


def test_the_token_is_compared_in_constant_time(monkeypatch):
    app = make_app()
    app.metrics._token = "right"
    compared = []
    real = metrics_module.same_text
    monkeypatch.setattr(metrics_module, "same_text", lambda a, b: compared.append((a, b)) or real(a, b))

    assert scrape(app, authorization="Bearer wrong").status_code == 401
    assert ("wrong", "right") in compared  # the token went through the constant-time comparison
    assert len(compared) == 2  # the scheme and the token are both compared, whatever the first said


def test_metrics_with_no_token_outside_development_warn(caplog):
    caplog.set_level(logging.WARNING, logger="rational")
    Metrics(App(debug=False))
    assert any("without a token" in r.getMessage() for r in caplog.records)
    caplog.clear()
    Metrics(App(debug=False), token=secrets.token_urlsafe())
    Metrics(App(debug=True))
    assert not caplog.records


def test_setting_up_metrics_checks_its_arguments():
    app = App()
    with pytest.raises(ValueError, match="empty"):
        Metrics(app, token="")
    with pytest.raises(ValueError, match="start with"):
        Metrics(app, path="metrics")

    @app.page("/metrics")
    class Clash(Page):
        def render(self):
            return Text("mine")

    with pytest.raises(ValueError, match="another path"):
        Metrics(app)
    assert app.metrics is None
    Metrics(app, path="/-/metrics")
    with pytest.raises(ValueError, match="already has metrics"):
        Metrics(app, path="/other")


# -- what the app counts --------------------------------------------------------------------------------


def test_a_path_with_a_value_in_it_counts_under_its_template():
    app = make_app()
    client = TestClient(app).http
    for n in (123, 456, 789):
        assert client.get(f"/users/{n}").status_code == 200

    text = scrape(app).text

    assert sample(text, "rational_http_requests_total", method="GET", route="/users/{user_id}", status="200") == 3
    assert (
        sample(
            text, "rational_http_request_duration_seconds_count", method="GET", route="/users/{user_id}", status="200"
        )
        == 3
    )
    labels = re.findall(r'\{(?:[^"}]|"[^"]*")*\}', text)  # not the values: a duration can hold the digits 789
    assert labels and not any(n in label for label in labels for n in ("123", "456", "789"))


def test_nothing_the_visitor_sends_becomes_a_label():
    app = make_app()
    client = TestClient(app).http
    for n in range(40):
        client.get(f"/no-such-page-{secrets.token_hex(4)}?q={n}")
    client.get("/users/not-a-number")
    client.request("FOOBAR", "/")
    client.request("BREW", "/users/1")
    client.get(
        "/", headers={"X-Request-ID": "visitor-chosen", "Referer": "https://evil.example", "User-Agent": "bot/1"}
    )

    text = scrape(app).text
    routes = {lab["route"] for lab, _ in samples(text, "rational_http_requests_total")}
    methods = {lab["method"] for lab, _ in samples(text, "rational_http_requests_total")}

    assert routes == {"unmatched", "/users/{user_id}", "/"}
    assert methods <= {"GET", "OTHER"} and "OTHER" in methods
    assert sample(text, "rational_http_requests_total", method="GET", route="unmatched", status="404") == 40
    for secret in ("no-such-page", "visitor-chosen", "evil.example", "bot/1", "FOOBAR", "BREW", "not-a-number"):
        assert secret not in text


def test_a_mounted_app_counts_as_a_mount_not_by_its_path(tmp_path):
    (tmp_path / "logo.txt").write_text("hi")
    app = make_app()
    app.static("/assets", str(tmp_path))
    client = TestClient(app).http
    client.get("/assets/logo.txt")
    client.get("/assets/other-" + secrets.token_hex(3))

    text = scrape(app).text

    assert {lab["route"] for lab, _ in samples(text, "rational_http_requests_total")} == {"mount"}
    assert "logo" not in text


def test_a_failing_request_counts_as_its_status():
    app = make_app()

    @app.fastapi.get("/boom")
    async def boom():
        raise RuntimeError("secret internals")

    client = StarletteClient(app, raise_server_exceptions=False)
    assert client.get("/boom").status_code == 500
    text = scrape(app).text

    assert sample(text, "rational_http_requests_total", method="GET", route="/boom", status="500") == 1
    assert "secret internals" not in text


def test_the_route_template_shows_in_the_request_log_too(caplog):
    app = make_app()
    caplog.set_level(logging.INFO, logger="rational")
    TestClient(app).http.get("/users/42")
    record = next(r for r in caplog.records if getattr(r, "rational_event", None) == "http.request.completed")

    assert record.rational_route == "/users/{user_id}" and record.rational_path == "/users/42"


def test_it_works_under_a_root_path():
    app = make_app()
    TestClient(app).http.get("/users/1")  # warm up: the same client class, no prefix
    prefixed = make_app()
    StarletteClient(prefixed, root_path="/prefix").get("/users/1")

    text = scrape(prefixed).text
    assert sample(text, "rational_http_requests_total", method="GET", route="/users/{user_id}", status="200") == 1
    assert "/prefix" not in text


def test_events_are_counted_by_outcome():
    app = make_app()
    view = TestClient(app).open("/")
    view.click("Count: 0")
    view.click("Count: 1")
    assert view.fire("c1.99", {}, check=False)["error"]  # a handler that does not exist

    text = scrape(app).text

    assert sample(text, "rational_events_total", outcome="ok") == 2
    assert sample(text, "rational_events_total", outcome="rejected") == 1
    assert sample(text, "rational_event_duration_seconds_count") == 3


def test_a_failing_handler_counts_as_failed_and_a_refused_one_as_rejected():
    app = make_app()
    metrics = app.metrics
    metrics._observe("event.dispatch.completed", {"status_code": 500, "duration_ms": 3.0})
    metrics._observe("event.dispatch.completed", {"status_code": 429, "duration_ms": 1.0})

    text = metrics.render()

    assert sample(text, "rational_events_total", outcome="failed") == 1
    assert sample(text, "rational_events_total", outcome="rejected") == 1


def test_page_views_held_are_counted_by_pool_and_push_connections_are_counted():
    app = make_app()
    client = TestClient(app)
    view = client.open("/")  # a first-time visitor: the small pool

    text = scrape(app).text
    assert sample(text, "rational_page_views", pool="new") == 1
    assert sample(text, "rational_page_views", pool="main") == 0
    assert sample(text, "rational_push_connections") == 0

    view.click("Count: 0")  # the cookie came back: the main pool
    runtime = app.pages.values()[0]
    queue = runtime.push.subscribe()

    text = scrape(app).text
    assert sample(text, "rational_page_views", pool="main") == 1
    assert sample(text, "rational_page_views", pool="new") == 0
    assert sample(text, "rational_push_connections") == 1
    runtime.push.unsubscribe(queue)
    assert sample(scrape(app).text, "rational_push_connections") == 0


async def test_jobs_are_counted_by_name_and_outcome():
    app = make_app()
    jobs = Jobs(app)
    calls = []

    @jobs.job(name="send_receipt")
    async def send_receipt() -> None:
        calls.append(1)

    @jobs.job(name="always_fails", retries=1, backoff=0)
    async def always_fails() -> None:
        raise RuntimeError("nope")

    await send_receipt.enqueue()
    await always_fails.enqueue()
    for _ in range(3):
        await jobs.run_pending()

    text = app.metrics.render()
    assert sample(text, "rational_jobs_total", job="send_receipt", outcome="succeeded") == 1
    assert sample(text, "rational_jobs_total", job="always_fails", outcome="retried") == 1
    assert sample(text, "rational_jobs_total", job="always_fails", outcome="failed") == 1


async def test_jobs_run_the_same_without_metrics():
    app = App()
    jobs = Jobs(app)

    @jobs.job()
    async def ok() -> None: ...

    await ok.enqueue()
    assert await jobs.run_pending() == 1
    Metrics(app)  # added later: counted from then on
    await ok.enqueue()
    await jobs.run_pending()
    assert sample(app.metrics.render(), "rational_jobs_total", job=next(iter(jobs.registry)), outcome="succeeded") == 1


def test_rate_limit_refusals_are_counted_by_who_is_limited():
    app = App(debug=False, limits=Limits(event_burst=2, event_rate=0.001, new_visitor_pages="1/minute"))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Clicker()

    Metrics(app)
    assert TestClient(app).http.get("/", headers={"accept": "text/html"}).status_code == 200
    assert TestClient(app).http.get("/", headers={"accept": "text/html"}).status_code == 429  # a second first visit

    assert sample(scrape(app).text, "rational_rate_limit_refusals_total", limit="ip") == 1


def test_event_floods_are_counted_as_refusals():
    app = make_app()
    app.limits = Limits(event_burst=2, event_rate=0.001)
    view = TestClient(app).open("/")
    view.click("Count: 0")
    view.click("Count: 1")
    assert view.click("Count: 2", check=False)["error"]["code"] == "rate_limited"

    assert sample(scrape(app).text, "rational_rate_limit_refusals_total", limit="events") == 1


def test_a_limit_on_a_handler_is_counted_by_its_kind():
    app = make_app()
    view = TestClient(app).open("/")
    assert not view.click("Limited").get("error")
    assert view.click("Limited", check=False)["error"]["code"] == "rate_limited"

    assert sample(scrape(app).text, "rational_rate_limit_refusals_total", limit="session") == 1


def test_your_own_metrics_appear_next_to_the_built_in_ones():
    app = make_app()
    orders = app.metrics.counter("shop_orders_total", "Orders placed.", labels=("status",))
    latency = app.metrics.histogram("shop_checkout_seconds", "Checkout time.")
    orders.inc(status="paid")
    latency.observe(0.3)

    text = scrape(app).text

    assert sample(text, "shop_orders_total", status="paid") == 1
    assert sample(text, "shop_checkout_seconds_count") == 1


def test_a_failing_observer_does_not_break_the_request(caplog):
    app = make_app()
    app.logging.observers.append(lambda event, fields: 1 / 0)

    assert TestClient(app).http.get("/users/1").status_code == 200
    assert any("observer" in r.getMessage() for r in caplog.records)
