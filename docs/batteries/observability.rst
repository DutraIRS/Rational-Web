Error reporting
===============

``app.on_error`` hooks receive every unhandled exception, from pages, event handlers, ``@remote``
methods, raw endpoints, uploads, jobs, a page's background tasks and sockets, with where it happened.
That is where Sentry and similar services plug in::

    import sentry_sdk

    @app.on_error
    def report(info):                         # an ErrorInfo
        with sentry_sdk.new_scope() as scope:
            # "page", "event", "remote", "endpoint", "upload", "job", "task" or "socket"
            scope.set_tag("kind", info.kind)
            scope.set_context("rational", info.extra)
            sentry_sdk.capture_exception(info.exc)

Hooks may be ``async``. A hook that raises is logged and skipped: error reporting never breaks
error handling. Failed jobs are reported on every attempt, with ``info.extra["final"]`` set on the
last one.
