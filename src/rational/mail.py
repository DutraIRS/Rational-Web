"""Sending email: messages written as components, delivered by SMTP or an email API.

::

    mailer = Mailer(app, SMTP("smtp.example.com", username=..., password=...), sender="Shop <hi@shop.example>")

    class Welcome(Component):
        name: str

        def render(self):
            return Column(Heading(f"Welcome, {self.name}"), Text("Thanks for joining."), gap="md")

    await mailer.send("ada@example.com", "Welcome", Welcome(name="Ada"))

A component's ``Style`` is written into each element's ``style`` attribute, with theme colors and
sizes filled in, because most email clients ignore stylesheets and CSS variables (hover and
responsive variants are dropped). Rows and columns are written without flexbox, which Gmail
understands only in part. A plain-text version is made from the HTML. ``Console()`` prints
messages instead of sending them, for development; ``Memory()`` keeps them in ``outbox``, for tests.

Pass ``jobs=`` to send in the background, with retries, instead of while the request waits.
"""

from __future__ import annotations

import logging
import re
import smtplib
import ssl
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from email.message import EmailMessage
from email.utils import getaddresses, make_msgid, parseaddr
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any, Literal, Protocol

import anyio.to_thread
from pydantic import BaseModel, field_validator

from . import _http
from ._maillayout import for_mail
from .component import Component, Page
from .rendering.html import escape_attr, escape_text, to_html
from .rendering.nodes import Node
from .styling.compiler import StyleSheet
from .styling.style import Style
from .styling.theme import get_theme

if TYPE_CHECKING:
    from .app import App
    from .jobs import Jobs
    from .styling.compiler import StyleCompiler

log = logging.getLogger("rational.mail")

# A header field name: printable ASCII without the colon (RFC 5322), so it cannot forge the separator.
_HEADER_NAME = re.compile(r"[!-9;-~]+")

# Headers this module or the standard library writes: a custom one of these would be a mistake.
_WRITTEN_HERE = frozenset({"from", "to", "cc", "bcc", "subject", "reply-to", "message-id", "date", "mime-version"})

_RESUBSCRIBE_POST = "List-Unsubscribe=One-Click"


def _unsubscribe_headers(url: str) -> dict[str, str]:
    """The two headers of RFC 8058 one-click unsubscribe, which Gmail and Yahoo require of bulk senders."""
    target = url.strip()
    if not target.startswith("<"):
        target = f"<{target}>"
    return {"List-Unsubscribe": target, "List-Unsubscribe-Post": _RESUBSCRIBE_POST}


class Email(BaseModel):
    """One message, ready to send."""

    sender: str
    to: list[str]
    subject: str
    html: str
    text: str
    cc: list[str] = []
    bcc: list[str] = []
    reply_to: str | None = None
    headers: dict[str, str] = {}

    @field_validator("sender", "to", "cc", "bcc", "subject", "reply_to")
    @classmethod
    def _one_line(cls, value: Any) -> Any:  # a line break in a header could add headers (injection)
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, str) and ("\r" in item or "\n" in item):
                raise ValueError("must be a single line")
        return value

    @field_validator("to", "cc", "bcc")
    @classmethod
    def _one_address(cls, value: list[str]) -> list[str]:  # "me@a.example,boss@b.example" typed into a form is two
        for item in value:
            if len(getaddresses([item])) != 1:
                raise ValueError(f"{item!r}: each item is one address; give several as a list")
        return value

    @field_validator("headers")
    @classmethod
    def _headers(cls, value: dict[str, str]) -> dict[str, str]:
        """Check each custom header: a valid name, a single line, and not one the mailer writes itself."""
        for name, header_value in value.items():
            if not _HEADER_NAME.fullmatch(name):
                raise ValueError(f"{name!r} is not a valid header name")
            if "\r" in name or "\n" in name or "\r" in header_value or "\n" in header_value:
                raise ValueError(f"{name}: must be a single line")
            if name.lower() in _WRITTEN_HERE:
                raise ValueError(f"{name}: the mailer writes this header itself")
        return value

    @property
    def domain(self) -> str:
        """The sender's domain. It names this machine too: asking DNS for its real name can hang."""
        return parseaddr(self.sender)[1].rpartition("@")[2] or "localhost"

    def message(self) -> EmailMessage:
        """The message as a standard-library ``EmailMessage`` (text and HTML alternatives)."""
        msg = EmailMessage()
        msg["From"] = self.sender
        msg["To"] = ", ".join(self.to)
        if self.cc:
            msg["Cc"] = ", ".join(self.cc)
        if self.reply_to:
            msg["Reply-To"] = self.reply_to
        msg["Subject"] = self.subject
        msg["Message-ID"] = make_msgid(domain=self.domain)
        for name, value in self.headers.items():
            msg[name] = value
        msg.set_content(self.text)
        msg.add_alternative(self.html, subtype="html")
        return msg


class MailBackend(Protocol):
    """Something that can send an ``Email``."""

    async def send(self, email: Email) -> None:
        """Send the email."""
        ...


_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


class SMTP:
    """Any SMTP server. ``security``: ``"starttls"`` (port 587), ``"tls"`` (port 465) or ``"none"``.

    With ``"none"`` nothing is encrypted, so a ``username`` (whose password would cross the network in
    clear text) is refused unless the server runs on this machine.
    """

    def __init__(
        self,
        host: str,
        port: int | None = None,
        *,
        username: str | None = None,
        password: str | None = None,
        security: Literal["starttls", "tls", "none"] = "starttls",
        timeout: float = 15.0,
    ) -> None:
        if security not in ("starttls", "tls", "none"):
            raise ValueError('security must be "starttls", "tls" or "none"')
        if security == "none" and username is not None and host not in _LOCAL_HOSTS:
            raise ValueError(
                f'refusing to send an SMTP password in clear text to {host}: use security="starttls" or "tls"'
            )
        self.host = host
        self.port = port or {"starttls": 587, "tls": 465, "none": 25}[security]
        self.username = username
        self.password = password
        self.security = security
        self.timeout = timeout

    async def send(self, email: Email) -> None:
        """Send the email over SMTP, in a worker thread."""
        await anyio.to_thread.run_sync(self._send, email)

    def _send(self, email: Email) -> None:
        context = ssl.create_default_context()
        server: smtplib.SMTP
        if self.security == "tls":
            server = smtplib.SMTP_SSL(
                self.host, self.port, local_hostname=email.domain, timeout=self.timeout, context=context
            )
        else:
            server = smtplib.SMTP(self.host, self.port, local_hostname=email.domain, timeout=self.timeout)
        with server:
            if self.security == "starttls":
                server.starttls(context=context)
            if self.username is not None:
                server.login(self.username, self.password or "")
            server.send_message(email.message(), to_addrs=[*email.to, *email.cc, *email.bcc])


class Resend:
    """The Resend API (resend.com)."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    async def send(self, email: Email) -> None:
        """Send the email through the Resend API."""
        body: dict[str, Any] = {"from": email.sender, "to": email.to, "subject": email.subject}
        body |= {"html": email.html, "text": email.text}
        if email.cc:
            body["cc"] = email.cc
        if email.bcc:
            body["bcc"] = email.bcc
        if email.reply_to:
            body["reply_to"] = email.reply_to
        if email.headers:
            body["headers"] = dict(email.headers)
        headers = {"Authorization": f"Bearer {self.api_key}"}
        await _http.request("POST", "https://api.resend.com/emails", json_body=body, headers=headers)


class Postmark:
    """The Postmark API (postmarkapp.com)."""

    def __init__(self, server_token: str, *, stream: str = "outbound") -> None:
        self.server_token = server_token
        self.stream = stream

    async def send(self, email: Email) -> None:
        """Send the email through the Postmark API."""
        body: dict[str, Any] = {"From": email.sender, "To": ", ".join(email.to), "Subject": email.subject}
        body |= {"HtmlBody": email.html, "TextBody": email.text, "MessageStream": self.stream}
        if email.cc:
            body["Cc"] = ", ".join(email.cc)
        if email.bcc:
            body["Bcc"] = ", ".join(email.bcc)
        if email.reply_to:
            body["ReplyTo"] = email.reply_to
        if email.headers:
            body["Headers"] = [{"Name": name, "Value": value} for name, value in email.headers.items()]
        headers = {"X-Postmark-Server-Token": self.server_token}
        await _http.request("POST", "https://api.postmarkapp.com/email", json_body=body, headers=headers)


class Console:
    """Logs each message instead of sending it (development)."""

    instant = True  # nothing to wait for

    async def send(self, email: Email) -> None:
        """Log the email instead of sending it."""
        log.warning("email to %s: %s\n\n%s", ", ".join(email.to), email.subject, email.text)


class Memory:
    """Keeps each message in ``outbox`` instead of sending it (tests)."""

    instant = True  # nothing to wait for

    def __init__(self) -> None:
        self.outbox: list[Email] = []

    async def send(self, email: Email) -> None:
        """Add the email to ``outbox``."""
        self.outbox.append(email)


class Mailer:
    """Composes messages and hands them to ``backend``; with ``jobs``, in the background with retries."""

    def __init__(self, app: App, backend: MailBackend, *, sender: str, jobs: Jobs | None = None) -> None:
        self.app = app
        self.backend = backend
        self.sender = sender
        self._deliver = None
        if jobs is not None:
            self._deliver = jobs.job(name="rational.mail.deliver", retries=5, backoff=4.0)(self._deliver_now)

    async def send(
        self,
        to: str | Sequence[str],
        subject: str,
        body: Component | Node | str,
        *,
        text: str | None = None,
        cc: Sequence[str] = (),
        bcc: Sequence[str] = (),
        reply_to: str | None = None,
        headers: Mapping[str, str] | None = None,
        unsubscribe: str | None = None,
    ) -> None:
        """Send ``body`` (a component, an element tree or trusted HTML) to ``to``.

        ``text`` replaces the plain-text version made from the HTML. ``headers`` adds custom headers
        (not the ones the mailer writes itself, and one line each). ``unsubscribe`` is an unsubscribe
        URL: it writes the two ``List-Unsubscribe`` headers of RFC 8058, so Gmail and Yahoo treat the
        message as list mail and offer one-click unsubscribing.
        """
        email = await self.compose(
            to, subject, body, text=text, cc=cc, bcc=bcc, reply_to=reply_to, headers=headers, unsubscribe=unsubscribe
        )
        if self._deliver is not None:
            await self._deliver.enqueue(email.model_dump())
        else:
            await self.backend.send(email)

    @property
    def waits(self) -> bool:
        """Whether ``send`` waits for a mail server, rather than queueing a job or finishing at once."""
        return self._deliver is None and not getattr(self.backend, "instant", False)

    async def compose(
        self,
        to: str | Sequence[str],
        subject: str,
        body: Component | Node | str,
        *,
        text: str | None = None,
        cc: Sequence[str] = (),
        bcc: Sequence[str] = (),
        reply_to: str | None = None,
        headers: Mapping[str, str] | None = None,
        unsubscribe: str | None = None,
    ) -> Email:
        """The message ``send`` would deliver, without sending it."""
        html = body if isinstance(body, str) else await render_email(self.app, body, subject)
        extra = dict(headers or {})
        if unsubscribe is not None:
            extra.update(_unsubscribe_headers(unsubscribe))
        return Email(
            sender=self.sender,
            to=[to] if isinstance(to, str) else list(to),
            subject=subject,
            html=html,
            text=text if text is not None else html_to_text(html),
            cc=list(cc),
            bcc=list(bcc),
            reply_to=reply_to,
            headers=extra,
        )

    async def _deliver_now(self, email: dict[str, Any]) -> None:
        await self.backend.send(Email.model_validate(email))


class _InlineSheet(StyleSheet):
    """Remembers each class's plain declarations, to write them into ``style`` attributes."""

    def __init__(self, sheet_compiler: StyleCompiler) -> None:
        super().__init__(sheet_compiler)
        self.declarations: dict[str, str] = {}

    def use(self, style: Style) -> str:
        name = super().use(style)
        self.declarations.setdefault(name, self.compiler.declarations(style))
        return name


_VAR = re.compile(r"var\(--rw-([a-z0-9-]+)(?:,[^()]*)?\)")


class _Tree(Page):
    """Renders an email's body, a component or a plain element tree (``Column(...)``), as a page."""

    tree: Component | Node

    def render(self) -> Component | Node:
        return self.tree


async def render_email(app: App, body: Component | Node, subject: str) -> str:
    """``body`` as a complete HTML email, its styles inlined and theme values filled in."""
    from .context import Context
    from .runtime import PageRuntime

    sheet = _InlineSheet(app.compiler)
    runtime = PageRuntime(_Tree(tree=body), Context(app), sheet)
    tokens: dict[str, str] = {}
    for name, value in re.findall(r"--rw-([a-z0-9-]+):([^;}]+)", (app.theme or get_theme("modern")).css("light")):
        tokens.setdefault(name, value.strip())  # the light values: the first definition of each token

    def resolve(css: str) -> str:
        for _ in range(5):  # tokens may refer to other tokens
            css, n = _VAR.subn(lambda m: tokens.get(m.group(1), m.group(0)), css)
            if not n:
                break
        return css

    try:
        root = _inline(await runtime.render_page(), sheet.declarations, resolve)
    finally:
        runtime.dispose()
    body_style = resolve("margin:0;padding:24px;background:var(--rw-color-background);")
    body_style += resolve("color:var(--rw-color-on-background);font-family:var(--rw-font-body)")
    return (
        f'<!doctype html><html lang="{escape_attr(app.lang)}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{escape_text(subject)}</title></head><body style="{escape_attr(body_style)}">'
        f"{to_html(root)}</body></html>"
    )


def _inline(node: Any, declarations: dict[str, str], resolve: Callable[[str], str]) -> Any:
    if not isinstance(node, Node):
        return node
    classes = str(node.attr("class") or "").split()
    styles = "".join(declarations.get(c, "") for c in classes)
    rest = [c for c in classes if c not in declarations]
    attrs = [
        (n, v) for n, v in node.attrs if n not in ("class", "style") and not n.startswith("data-rw-")
    ]  # no runtime
    if rest:
        attrs.insert(0, ("class", " ".join(rest)))
    if styles or node.attr("style"):
        attrs.append(("style", resolve(styles + str(node.attr("style") or ""))))  # escaped when written
    kids = tuple(_inline(c, declarations, resolve) for c in node.children)
    return for_mail(replace(node, attrs=tuple(attrs), children=kids))


_BLOCKS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "tr", "table", "section", "header", "footer"}


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0
        self.href: list[str | None] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("head", "style", "script"):
            self.skip += 1
        elif tag in _BLOCKS:
            self.parts.append("\n\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "td":
            self.parts.append(" ")
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "a":
            self.href.append(dict(attrs).get("href"))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("head", "style", "script"):
            self.skip -= 1
        elif tag in _BLOCKS:
            self.parts.append("\n\n")
        elif tag == "a" and self.href:
            href = self.href.pop()
            if href and not href.startswith("#"):
                self.parts.append(f" ({href})")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(re.sub(r"\s+", " ", data))


def html_to_text(html: str) -> str:
    """A readable plain-text version of an HTML message: paragraphs kept, links written out."""
    parser = _Text()
    parser.feed(html)
    parser.close()
    lines = (line.strip() for line in "".join(parser.parts).splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"
