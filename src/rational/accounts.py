"""Account emails: password recovery, email verification and sign-in links.

Subclass :class:`Accounts` with the four lookups your user model needs, then call the flows from
your pages and services::

    class ShopAccounts(Accounts):
        async def find(self, email):                   # the user with this address, or None
            return (await users.find(User.email == email.lower(), limit=1) or [None])[0]

        async def get(self, user_id):                  # the user with this id, or None
            return await users.get(int(user_id))

        async def save_password(self, user, password_hash):
            await users.update(user.id, password=password_hash)

        async def mark_verified(self, user):
            await users.update(user.id, verified=True)

    accounts = ShopAccounts(app, mailer, base_url="https://shop.example")

    await accounts.send_reset(form.email)              # "If that address has an account, ..."
    user = await accounts.reset(token, form.password)  # on /reset-password?token=...

Links are signed with the app's secret key and expire. A reset link is tied to the current password,
so it works once; a verification link is tied to the address; a sign-in link works once. The
``send_*`` methods answer the same whether or not an account exists, and in about the same time:
they never wait for a mail server (for an existing account they also render the message and sign a
token, which takes a little longer). They send at most one message per address and purpose every
``resend_after`` seconds.

Mail scanners open links to check them, so a page at a sign-in link should ask for a click before
calling ``sign_in``: opening the link must not use it up.
"""

from __future__ import annotations

import base64
import hashlib
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, ClassVar
from urllib.parse import urlencode

from .components.basic import ButtonLink, Heading, Text
from .components.layout import Column
from .errors import FieldError
from .messages import Message
from .security import InvalidToken, Signer, ahash_password
from .stores import KeyValueStore, claim_once, store_for

if TYPE_CHECKING:
    from .app import App
    from .mail import Mailer
    from .rendering.nodes import Node


class Accounts(ABC):
    """Password recovery, email verification and sign-in links for your users.

    Subclass it and write :meth:`find` and :meth:`get` for your user model; :meth:`save_password` too
    for password resets, and :meth:`mark_verified` for email verification.

    ``store`` remembers used sign-in links and recent messages, so a link works once on every worker. It
    defaults to the app's persistent session store's, and to this process's memory without one.
    """

    reset_path: ClassVar[str] = "/reset-password"
    verify_path: ClassVar[str] = "/verify-email"
    sign_in_path: ClassVar[str] = "/sign-in/link"
    reset_ttl: ClassVar[float] = 60 * 60
    verify_ttl: ClassVar[float] = 3 * 24 * 60 * 60
    sign_in_ttl: ClassVar[float] = 15 * 60
    resend_after: ClassVar[float] = 60
    min_password_length: ClassVar[int] = 8

    def __init__(
        self,
        app: App,
        mailer: Mailer,
        *,
        base_url: str,
        secret: str | None = None,
        store: KeyValueStore | None = None,
    ) -> None:
        self.app = app
        self.mailer = mailer
        self.base_url = base_url.rstrip("/")
        self._secret = secret
        self.store = store_for(app, store)

    async def _once(self, purpose: str, value: str, ttl: float) -> bool:
        # Hashed: typed addresses are of any length, and must not be readable in a copy of the store.
        key = hashlib.sha256(value.encode()).hexdigest()
        return await claim_once(self.store, f"rational:accounts:{purpose}:{key}", ttl)

    # -- your user model ----------------------------------------------------------------------------

    @abstractmethod
    async def find(self, email: str) -> Any | None:
        """The user with this email address, or ``None``."""

    @abstractmethod
    async def get(self, user_id: str) -> Any | None:
        """The user with this id (as text), or ``None``."""

    async def save_password(self, user: Any, password_hash: str) -> None:
        """Store a new password hash (from :func:`~rational.security.hash_password`). Needed for resets."""
        raise NotImplementedError(f"{type(self).__name__}.save_password is needed to reset passwords")

    async def mark_verified(self, user: Any) -> None:
        """Record that the user controls their email address. Needed for verification links."""
        raise NotImplementedError(f"{type(self).__name__}.mark_verified is needed to verify addresses")

    def user_id(self, user: Any) -> str:
        """The id of ``user`` as text: ``user.id`` by default."""
        return str(user.id)

    def email_of(self, user: Any) -> str:
        """The email address of ``user``: ``user.email`` by default."""
        return str(user.email)

    def password_of(self, user: Any) -> str:
        """The stored password hash of ``user``: ``user.password`` by default."""
        return str(user.password)

    # -- the messages: override to change the wording or translate ----------------------------------

    def reset_message(self, user: Any, link: str) -> tuple[str, Node]:
        """The subject and body of the password reset email; ``link`` is the one-time reset URL."""
        return "Reset your password", Column(
            Heading("Reset your password", level=2),
            Text("Someone asked to reset the password of this account. If it was you, choose a new one:"),
            ButtonLink("Choose a new password", href=link),
            Text(f"The link works once, for {int(self.reset_ttl // 60)} minutes. If it was not you, ignore this."),
            gap="md",
        )

    def verify_message(self, user: Any, link: str) -> tuple[str, Node]:
        """The subject and body of the address confirmation email; ``link`` confirms the address."""
        return "Confirm your email address", Column(
            Heading("Confirm your email address", level=2),
            ButtonLink("Confirm my address", href=link),
            Text("If you did not create an account, ignore this message."),
            gap="md",
        )

    def sign_in_message(self, user: Any, link: str) -> tuple[str, Node]:
        """The subject and body of the sign-in link email; ``link`` signs the user in once."""
        return "Your sign-in link", Column(
            Heading("Sign in", level=2),
            ButtonLink("Sign in", href=link),
            Text(f"The link works once, for {int(self.sign_in_ttl // 60)} minutes. If it was not you, ignore this."),
            gap="md",
        )

    # -- flows --------------------------------------------------------------------------------------

    async def send_reset(self, email: str) -> None:
        """Email a password reset link, if ``email`` belongs to an account."""
        user = await self._recipient("reset", email)
        if user is not None:
            link = self._link(self.reset_path, "reset", user, self._credentials(user))
            await self._send(user, self.reset_message(user, link))

    async def reset(self, token: str, password: str) -> Any:
        """Set a new password from a reset link and return the user. Raises ``InvalidToken`` or ``FieldError``."""
        if len(password) < self.min_password_length:
            raise FieldError("password", Message("rw.accounts.password_too_short", count=self.min_password_length))
        user = await self._check("reset", token, self.reset_ttl, self._credentials)
        await self._use(token, self.reset_ttl)
        await self.save_password(user, await ahash_password(password))
        return user

    async def send_verification(self, user: Any) -> None:
        """Email a link that confirms the user's address."""
        if await self._once("verify", self.email_of(user).lower(), self.resend_after):
            link = self._link(self.verify_path, "verify", user, self.email_of(user))
            await self._send(user, self.verify_message(user, link))

    async def verify(self, token: str) -> Any:
        """Confirm an address from a verification link and return the user. Raises ``InvalidToken``."""
        user = await self._check("verify", token, self.verify_ttl, self.email_of)
        await self.mark_verified(user)
        return user

    async def send_sign_in_link(self, email: str) -> None:
        """Email a one-time sign-in link, if ``email`` belongs to an account."""
        user = await self._recipient("sign_in", email)
        if user is not None:
            link = self._link(self.sign_in_path, "sign_in", user, self.email_of(user))
            await self._send(user, self.sign_in_message(user, link))

    async def sign_in(self, token: str) -> Any:
        """The user a sign-in link belongs to; the link then stops working. Raises ``InvalidToken``.

        Sign them in yourself: ``self.context.session.login(accounts.user_id(user))``.
        """
        user = await self._check("sign_in", token, self.sign_in_ttl, self.email_of)
        await self._use(token, self.sign_in_ttl)
        return user

    def session_stamp(self, user: Any) -> str:
        """A short text that changes when the user's password does. Keep it in the session at sign-in, and have
        your authenticator refuse a session with another one: a new password then signs out every other browser."""
        return self._fingerprint("session", self.password_of(user))

    # -- internals ----------------------------------------------------------------------------------

    def _credentials(self, user: Any) -> str:
        """What a reset link is tied to: it dies with the password it replaces, and with the address it was sent to."""
        return f"{self.password_of(user)}\0{self.email_of(user)}"

    async def _use(self, token: str, ttl: float) -> None:
        if not await self._once("used", token.rpartition(".")[2], ttl):
            raise InvalidToken("already used")

    def _signer(self, purpose: str) -> Signer:
        salt = f"rational.accounts.{purpose}"
        return Signer(self._secret, salt=salt) if self._secret else self.app.signer(salt)

    @staticmethod
    def _fingerprint(purpose: str, value: str) -> str:  # never the secret itself in a link
        digest = hashlib.sha256(f"{purpose}\0{value}".encode()).digest()[:12]
        return base64.urlsafe_b64encode(digest).decode()

    def _link(self, path: str, purpose: str, user: Any, bound_to: str) -> str:
        token = self._signer(purpose).sign([self.user_id(user), self._fingerprint(purpose, bound_to)])
        return f"{self.base_url}{path}?{urlencode({'token': token})}"

    async def _check(self, purpose: str, token: str, ttl: float, bound_to: Any) -> Any:
        user_id, fingerprint = self._signer(purpose).unsign(token, max_age=ttl)
        user = await self.get(str(user_id))
        if user is None or fingerprint != self._fingerprint(purpose, bound_to(user)):
            raise InvalidToken("no longer valid")
        return user

    async def _recipient(self, purpose: str, email: str) -> Any | None:
        if not await self._once(purpose, email.strip().lower(), self.resend_after):
            return None  # sent a moment ago: do not flood the inbox
        return await self.find(email.strip())

    async def _send(self, user: Any, message: tuple[str, Node]) -> None:
        subject, body = message
        sending = self.mailer.send(self.email_of(user), subject, body)
        if self.mailer.waits:
            self.app.background.spawn(sending)  # how long a mail server takes must not tell who has an account
        else:
            await sending
