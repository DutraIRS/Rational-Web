"""Prometheus metrics, written by hand in the text exposition format (no ``prometheus_client``).

::

    metrics = Metrics(app, token=os.environ["METRICS_TOKEN"])      # GET /metrics, with a bearer token

    orders = metrics.counter("shop_orders_total", "Orders placed.", labels=("status",))
    orders.inc(status="paid")

The app counts HTTP requests and their duration (by method, route *template* and status), events,
page views held, open push connections, jobs and rate-limit refusals. Each worker process counts for itself:
see the documentation for what that means when you scrape several.

Label values must come from your code, never from the visitor: every distinct value makes a new time series
that the process holds in memory for as long as it runs. The built-in metrics label by route template
(``/users/{id}``, never ``/users/123``), by a fixed set of methods and by outcomes the framework names.
Each metric stops adding series past ``max_series`` and logs a warning instead of growing without end.
"""

from __future__ import annotations

import logging
import math
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Generic, TypeVar, cast

from fastapi import Request, Response

from .security import same_text

if TYPE_CHECKING:
    from .app import App

log = logging.getLogger("rational")

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
DEFAULT_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)  # seconds
MAX_SERIES = 1000
METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})  # others are visitor input

_NAME = re.compile(r"[a-zA-Z_:][a-zA-Z0-9_:]*\Z")
_LABEL = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*\Z")

LabelValues = tuple[str, ...]
S = TypeVar("S")
_M = TypeVar("_M", bound="_Metric[Any]")


# -- the text format -------------------------------------------------------------------------------


def _clean(text: str) -> str:
    """``text`` as valid UTF-8: a lone surrogate (from a bad cookie, say) would fail when the response is encoded."""
    return text.encode("utf-8", "replace").decode("utf-8")


def escape_label_value(value: str) -> str:
    """A label value for between the quotes: backslash, double quote and newline are escaped."""
    return _clean(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def escape_help(text: str) -> str:
    """``# HELP`` text: backslash and newline are escaped (a quote is not)."""
    return _clean(text).replace("\\", "\\\\").replace("\n", "\\n")


def format_value(value: float) -> str:
    """A sample value: ``+Inf``, ``-Inf`` and ``NaN`` as Prometheus spells them, whole numbers without a point."""
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return repr(float(value))


def _sample(name: str, names: Sequence[str], values: Sequence[str], value: float) -> str:
    pairs = ",".join(f'{n}="{escape_label_value(v)}"' for n, v in zip(names, values, strict=True))
    return f"{name}{{{pairs}}} {format_value(value)}" if pairs else f"{name} {format_value(value)}"


# -- metric types -----------------------------------------------------------------------------------


class _Metric(Generic[S]):
    """A name, a help text, label names and one value per combination of label values (a series)."""

    kind = ""

    def __init__(self, name: str, help: str, labels: Sequence[str], max_series: int) -> None:
        if not _NAME.match(name):
            raise ValueError(
                f"{name!r} is not a valid metric name (letters, digits, _ and :, not starting with a digit)"
            )
        for label in labels:
            if not _LABEL.match(label) or label.startswith("__"):
                raise ValueError(
                    f"{label!r} is not a valid label name (letters, digits and _, not starting with a digit or __)"
                )
        if len(set(labels)) != len(labels):
            raise ValueError("label names must be distinct")
        self.name = name
        self.help = help
        self.labels = tuple(labels)
        self.max_series = max_series
        self._series: dict[LabelValues, S] = {}
        self._lock = threading.Lock()
        self._full = False

    def _key(self, labels: Mapping[str, Any]) -> LabelValues:
        if labels.keys() != set(self.labels):
            raise ValueError(f"{self.name} takes the labels {list(self.labels) or 'none'}, not {sorted(labels)}")
        return tuple(str(labels[name]) for name in self.labels)

    def _slot(self, labels: Mapping[str, Any], make: Callable[[], S]) -> S | None:
        """The series for ``labels``, made when it is new; ``None`` when the metric already holds ``max_series``."""
        key = self._key(labels)
        series = self._series.get(key)
        if series is not None:
            return series
        if len(self._series) >= self.max_series:
            if not self._full:
                self._full = True
                log.warning(
                    "metric %s holds %d series and drops new ones: a label takes too many values",
                    self.name,
                    self.max_series,
                )
            return None
        return self._series.setdefault(key, make())

    def _header(self) -> list[str]:
        return [f"# HELP {self.name} {escape_help(self.help)}", f"# TYPE {self.name} {self.kind}"]

    def render(self) -> list[str]:
        raise NotImplementedError


class Counter(_Metric[list[float]]):
    """A number that only goes up: requests served, orders placed. Name it ``..._total``."""

    kind = "counter"

    def inc(self, amount: float = 1.0, /, **labels: Any) -> None:
        """Add ``amount`` (not negative) to the series for ``labels``.

        Raises:
            ValueError: ``amount`` is negative, or ``labels`` are not the ones the counter was made with.
        """
        if amount < 0:
            raise ValueError("a counter only goes up; use a gauge for a number that also goes down")
        with self._lock:
            cell = self._slot(labels, lambda: [0.0])
            if cell is not None:
                cell[0] += amount

    def value(self, **labels: Any) -> float:
        """The current value of the series for ``labels`` (0 if it has not been counted yet)."""
        cell = self._series.get(self._key(labels))
        return cell[0] if cell is not None else 0.0

    def render(self) -> list[str]:
        """The counter in the Prometheus text format: its header, then one line per series."""
        with self._lock:
            rows = sorted((key, cell[0]) for key, cell in self._series.items())
        return [*self._header(), *(_sample(self.name, self.labels, key, value) for key, value in rows)]


class Gauge(_Metric[list[float]]):
    """A number that goes up and down: connections open, items queued."""

    kind = "gauge"

    def __init__(self, name: str, help: str, labels: Sequence[str], max_series: int) -> None:
        super().__init__(name, help, labels, max_series)
        self._function: Callable[[], Any] | None = None

    def set(self, value: float, /, **labels: Any) -> None:
        """Set the series for ``labels`` to ``value``."""
        with self._lock:
            cell = self._slot(labels, lambda: [0.0])
            if cell is not None:
                cell[0] = value

    def inc(self, amount: float = 1.0, /, **labels: Any) -> None:
        """Add ``amount`` to the series for ``labels``."""
        with self._lock:
            cell = self._slot(labels, lambda: [0.0])
            if cell is not None:
                cell[0] += amount

    def dec(self, amount: float = 1.0, /, **labels: Any) -> None:
        """Subtract ``amount`` from the series for ``labels``."""
        self.inc(-amount, **labels)

    def value(self, **labels: Any) -> float:
        """The current value of the series for ``labels`` (0 if it has not been set yet)."""
        cell = self._series.get(self._key(labels))
        return cell[0] if cell is not None else 0.0

    def set_function(self, function: Callable[[], Any]) -> None:
        """Read the gauge from ``function`` each time it is scraped, instead of setting it.

        Without labels, ``function()`` returns a number. With labels, it returns a mapping from the label
        values (a tuple, or a single string for one label) to numbers.
        """
        self._function = function

    def _collected(self) -> list[tuple[LabelValues, float]]:
        assert self._function is not None
        result = self._function()
        if not self.labels:
            return [((), float(result))]
        rows = [((key,) if isinstance(key, str) else tuple(map(str, key)), float(v)) for key, v in result.items()]
        for key, _ in rows:
            if len(key) != len(self.labels):
                raise ValueError(f"{self.name}: each key needs {len(self.labels)} label value(s)")
        return rows

    def render(self) -> list[str]:
        """The gauge in the Prometheus text format: its header, then one line per series.

        A gauge read from a function that fails is logged and left out, so it does not hide the other metrics.
        """
        if self._function is not None:
            try:
                rows = self._collected()
            except Exception:
                log.exception("could not read the gauge %s", self.name)
                return []  # a broken gauge must not hide every other metric
        else:
            with self._lock:
                rows = [(key, cell[0]) for key, cell in self._series.items()]
        return [*self._header(), *(_sample(self.name, self.labels, key, value) for key, value in sorted(rows))]


class _Observations:
    __slots__ = ("count", "counts", "total")

    def __init__(self, buckets: int) -> None:
        self.counts = [0] * buckets  # per bucket, not cumulative; the last one is +Inf
        self.total = 0.0
        self.count = 0


class Histogram(_Metric[_Observations]):
    """How long something took, or how big it was, counted in buckets (``le``: less than or equal)."""

    kind = "histogram"

    def __init__(
        self,
        name: str,
        help: str,
        labels: Sequence[str],
        max_series: int,
        buckets: Sequence[float] = DEFAULT_BUCKETS,
    ) -> None:
        super().__init__(name, help, labels, max_series)
        if "le" in self.labels:
            raise ValueError("'le' is the histogram's own label")
        bounds = [float(b) for b in buckets if not math.isinf(b)]  # +Inf is always there
        if not bounds or any(math.isnan(b) for b in bounds) or bounds != sorted(set(bounds)):
            raise ValueError("buckets must be numbers in increasing order")
        self.buckets = tuple(bounds)

    def observe(self, value: float, /, **labels: Any) -> None:
        """Count one observation (seconds, bytes, ...).

        Raises:
            ValueError: ``value`` is not a number, or ``labels`` are not the ones the histogram was made with.
        """
        if math.isnan(value):
            raise ValueError("cannot observe NaN")
        with self._lock:
            series = self._slot(labels, lambda: _Observations(len(self.buckets) + 1))
            if series is None:
                return
            index = next((i for i, bound in enumerate(self.buckets) if value <= bound), len(self.buckets))
            series.counts[index] += 1
            series.total += value
            series.count += 1

    def render(self) -> list[str]:
        """The histogram in the Prometheus text format: buckets, ``_sum`` and ``_count`` per series."""
        with self._lock:
            rows = sorted((key, list(o.counts), o.total, o.count) for key, o in self._series.items())
        lines = self._header()
        names = (*self.labels, "le")
        bounds = [repr(b) for b in self.buckets] + ["+Inf"]
        for key, counts, total, count in rows:
            running = 0
            for bound, n in zip(bounds, counts, strict=True):
                running += n
                lines.append(_sample(f"{self.name}_bucket", names, (*key, bound), running))
            lines.append(_sample(f"{self.name}_sum", self.labels, key, total))
            lines.append(_sample(f"{self.name}_count", self.labels, key, count))
        return lines


# -- the registry and the route ----------------------------------------------------------------------


class Metrics:
    """The app's metrics (``app.metrics``) and the route that serves them.

    With an ``app``, ``GET path`` answers in the Prometheus text format and the app's own metrics are counted.
    ``token`` makes the route require ``Authorization: Bearer <token>``. Without one, anyone who can reach the
    route reads your traffic and route names: do not expose it to the internet without a token, or without a
    firewall or proxy that keeps outsiders away. Without an ``app`` it is only a registry (``render()`` gives
    the text).

    Raises:
        ValueError: the app already has metrics, a page is registered at ``path``, or ``token`` is empty.
    """

    def __init__(self, app: App | None = None, *, path: str = "/metrics", token: str | None = None) -> None:
        if token is not None and not token:
            raise ValueError("token must not be empty")
        if not path.startswith("/"):
            raise ValueError("path must start with /")
        self.app = app
        self.path = path
        self._token = token
        self._metrics: dict[str, _Metric[Any]] = {}
        self._define_builtin()
        if app is not None:
            self._install(app)

    def _define_builtin(self) -> None:
        self._http = self.counter(
            "rational_http_requests_total",
            "HTTP requests answered.",
            labels=("method", "route", "status"),
            max_series=2000,
        )
        self._http_seconds = self.histogram(
            "rational_http_request_duration_seconds",
            "How long HTTP requests took, from the request to the end of the response.",
            labels=("method", "route", "status"),
            max_series=2000,
        )
        self._events = self.counter(
            "rational_events_total",
            "Events from the browser by outcome: ok, rejected (invalid input, no permission, a rate limit) or failed.",
            labels=("outcome",),
        )
        self._event_seconds = self.histogram("rational_event_duration_seconds", "How long event handlers took.")
        self._refusals = self.counter(
            "rational_rate_limit_refusals_total",
            "Requests refused for going over a rate limit, by who is limited: ip, user, session or events.",
            labels=("limit",),
        )
        self._jobs = self.counter(
            "rational_jobs_total",
            "Job runs by job name and outcome: succeeded, retried (it will run again) or failed (given up).",
            labels=("job", "outcome"),
        )

    def _install(self, app: App) -> None:
        path = self.path
        if app.metrics is not None:
            raise ValueError("this app already has metrics")
        if path in app.routes:
            raise ValueError(f"a page is registered at {path!r}; give Metrics another path=")
        app.metrics = self
        self.gauge("rational_page_views", "Live page views held in memory, by pool.", labels=("pool",)).set_function(
            app.pages.sizes
        )
        self.gauge("rational_push_connections", "Open server-sent-event and WebSocket streams of pages.").set_function(
            lambda: sum(len(page.push.subscribers) for page in app.pages.values())
        )
        app.logging.observers.append(self._observe)
        app.fastapi.add_api_route(path, self._serve, methods=["GET"], include_in_schema=False, response_model=None)
        if self._token is None and not app.debug:
            log.warning("metrics are served at %s without a token: anyone who can reach it can read them", path)

    # -- your own metrics ------------------------------------------------------------------------

    def counter(self, name: str, help: str, *, labels: Sequence[str] = (), max_series: int = MAX_SERIES) -> Counter:
        """A counter, made once: asking again for the same name and labels returns it.

        Raises:
            ValueError: the name or a label name is invalid, or the name is taken by another kind of metric or
                other labels.
        """
        return self._add(Counter(name, help, labels, max_series))

    def gauge(self, name: str, help: str, *, labels: Sequence[str] = (), max_series: int = MAX_SERIES) -> Gauge:
        """A gauge, made once (see :meth:`counter`)."""
        return self._add(Gauge(name, help, labels, max_series))

    def histogram(
        self,
        name: str,
        help: str,
        *,
        labels: Sequence[str] = (),
        buckets: Sequence[float] = DEFAULT_BUCKETS,
        max_series: int = MAX_SERIES,
    ) -> Histogram:
        """A histogram, made once (see :meth:`counter`). ``buckets`` are upper bounds; ``+Inf`` is added."""
        return self._add(Histogram(name, help, labels, max_series, buckets))

    def _add(self, metric: _M) -> _M:
        existing = self._metrics.get(metric.name)
        if existing is None:
            self._metrics[metric.name] = metric
            return metric
        same = type(existing) is type(metric) and existing.labels == metric.labels
        if not same or getattr(existing, "buckets", None) != getattr(metric, "buckets", None):
            raise ValueError(f"a metric named {metric.name!r} already exists, with another type, labels or buckets")
        return cast("_M", existing)  # the same class, checked above

    def render(self) -> str:
        """Every metric in the Prometheus text exposition format."""
        lines: list[str] = []
        for metric in self._metrics.values():
            lines.extend(metric.render())
        return "\n".join(lines) + "\n"

    # -- what the framework counts ------------------------------------------------------------------

    def _observe(self, event: str, fields: Mapping[str, Any]) -> None:
        """Called for every structured log record (see :meth:`rational.logging.Logging.record`)."""
        if event == "http.request.completed":
            method = fields.get("method", "")
            labels: dict[str, Any] = {
                "method": method if method in METHODS else "OTHER",
                "route": fields.get("route") or "unmatched",
                "status": str(fields.get("status_code", 0)),
            }
            self._http.inc(**labels)
            self._http_seconds.observe(fields.get("duration_ms", 0.0) / 1000, **labels)
        elif event == "event.dispatch.completed":
            status = fields.get("status_code", 200)
            refused = status >= 400 or bool(fields.get("error_code"))  # validation errors answer 200 with an error
            self._events.inc(outcome="failed" if status >= 500 else "rejected" if refused else "ok")
            self._event_seconds.observe(fields.get("duration_ms", 0.0) / 1000)

    def rate_limited(self, limit: str) -> None:
        """Count one request refused for going over a rate limit; ``limit`` says who is limited."""
        self._refusals.inc(limit=limit)

    def job_finished(self, job: str, outcome: str) -> None:
        """Count one run of the registered job ``job``: ``outcome`` is ``succeeded``, ``retried`` or ``failed``."""
        self._jobs.inc(job=job, outcome=outcome)

    async def _serve(self, request: Request) -> Response:
        if self._token is not None and not _bearer_matches(request.headers.get("authorization", ""), self._token):
            return Response(
                "Unauthorized", status_code=401, headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"}
            )
        return Response(self.render(), media_type=CONTENT_TYPE, headers={"Cache-Control": "no-store"})


def _bearer_matches(header: str, token: str) -> bool:
    scheme, _, presented = header.partition(" ")
    # Both sides are compared in every case, so the time taken says nothing about which part was wrong.
    right_scheme = same_text(scheme.lower(), "bearer")
    right_token = same_text(presented.strip(), token)
    return right_scheme and right_token


def refused(app: App | None, limit: str) -> None:
    """Count a request refused for going over a rate limit (``limit``: who is limited), if the app has metrics."""
    if app is not None and app.metrics is not None:
        app.metrics.rate_limited(limit)
