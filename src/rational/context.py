"""Per-request context: what server-side code may know about the caller."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fastapi import Request

    from .app import App
    from .backend.database import Database
    from .cookies import Cookies
    from .session import Session

from ._tracking import track_read
from .i18n import LANG_COOKIE
from .messages import localize
from .session import USER_KEY

_UNRESOLVED: Any = object()


class Context:
    """Bound to one HTTP request (a page view or an event).

    ``session`` is created lazily, so pages that never touch it set no cookie.
    """

    def __init__(self, app: App | None, request: Request | None = None, session: Session | None = None) -> None:
        self.app = app
        self.request = request
        self._session = session
        self.session_created = False
        self._user: Any = _UNRESOLVED
        self._locale: str | None = None
        self._cookies: Cookies | None = None
        self.websocket: Any = None  # set for Socket connections, which have no request

    @property
    def cookies(self) -> Cookies:
        """This request's cookies, and the ones to set on the response (see :mod:`rational.cookies`)."""
        if self._cookies is None:
            from .cookies import Cookies

            self._cookies = Cookies(self)
        return self._cookies

    @property
    def client_address(self) -> str | None:
        """The IP address the request came from, as the server sees it; ``None`` outside a request.

        Behind a reverse proxy this is the proxy's address, unless the server trusts the proxy's
        forwarded headers (``--prod`` with ``FORWARDED_ALLOW_IPS``).
        """
        connection = self.request if self.request is not None else self.websocket
        client = connection.client if connection is not None else None
        return client.host if client else None

    def release_request(self) -> None:
        """Keep what describes the request (its URL, headers and client address), and let the rest go.

        A page view holds the context of its latest request until the next one arrives. The request
        itself would keep its body alive with it (an event's payload, up to ``max_event_bytes``), and
        the server's connection.
        """
        if self.request is not None:
            from starlette.requests import Request as StarletteRequest

            self.request = StarletteRequest(self.request.scope)

    def apply_cookies(self, response: Any, *, secure: bool) -> None:
        if self._cookies is not None:
            self._cookies.apply(response, secure=secure)

    @property
    def session(self) -> Session:
        if self._session is None:
            if self.app is None:
                from .session import Session

                self._session = Session("detached")
            else:
                self._session = self.app.sessions.create()
            self.session_created = True
        return self._session

    def require_app(self, feature: str) -> App:
        """The app; a ``RuntimeError`` saying that ``feature`` needs one when there is none."""
        if self.app is None:
            raise RuntimeError(f"{feature} needs an App")
        return self.app

    def peek_session(self) -> Session | None:
        return self._session

    def discard_session(self) -> None:
        """Forget the session this request created: nothing saves it, and the browser gets no cookie."""
        if self._session is None or not self.session_created:
            return
        if self.app is not None:
            self.app.sessions.discard(self._session)
        self._session, self.session_created = None, False

    @property
    def locale(self) -> str:
        """The negotiated language tag (``App.lang`` when the app has no ``i18n``)."""
        if self._locale is None:
            app = self.app
            if app is None:
                self._locale = "en"
            elif app.i18n is None:
                self._locale = app.lang
            else:
                conn = self.request if self.request is not None else self.websocket  # a Socket has no request
                headers = conn.headers if conn is not None else {}
                cookies = conn.cookies if conn is not None else {}
                self._locale = app.i18n.negotiate(cookies.get(LANG_COOKIE), headers.get("accept-language"))
        return self._locale

    def t(self, key: str, **params: Any) -> str:
        """Translate ``key`` into this request's locale."""
        if self.app is None or self.app.i18n is None:
            return key
        return self.app.i18n.translate(self.locale, key, **params)

    def localize(self, value: Any) -> Any:
        """``value`` with the framework's :class:`~rational.messages.Message` texts in this request's locale."""
        return localize(value, self)

    @property
    def user(self) -> Any:
        """The authenticated principal, or ``None``."""
        if self._user is not _UNRESOLVED:
            return self._user
        session = self._session
        if session is None:
            track_read(("s", USER_KEY))  # a later login creates the session: re-render then
            return None
        return session.user

    def set_user(self, user: Any) -> None:
        """Used by custom authenticators (``App.authenticator``)."""
        self._user = user

    @property
    def db(self) -> Database:
        if self.app is None or self.app.db is None:
            raise RuntimeError("no database configured; pass App(database=...)")
        return self.app.db

    def require_user(self) -> Any:
        from .errors import Unauthorized

        user = self.user
        if user is None:
            raise Unauthorized
        return user
