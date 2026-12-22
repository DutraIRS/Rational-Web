"""Two-factor sign-in: codes from an authenticator app (TOTP, RFC 6238), and recovery codes.

Setting it up, for a signed-in user::

    two_factor = TwoFactor(app, issuer="Shop")

    secret = two_factor.new_secret()                     # keep it in the page's state until confirmed
    two_factor.qr_code(secret, account=user.email)       # scanned by the authenticator app
    if await two_factor.verify(form.code, secret, user_id=user.id):
        codes = new_recovery_codes()                     # show them once
        await save(user, totp_secret=box.seal(secret), recovery=[hash_recovery_code(c) for c in codes])

Signing in, after the password was right::

    if user.totp_secret:
        two_factor.begin(self.context.session, user.id)  # half signed in
        self.navigate("/login/code")
    else:
        self.context.session.login(user.id)

    # on /login/code
    user = await get_user(two_factor.pending(session))
    result = await two_factor.complete(session, form.code, box.open(user.totp_secret), recovery=user.recovery)
    if result is None:
        raise FieldError("code", "Wrong code")
    if result.recovery_code:                             # a recovery code works once: forget it
        await remove_recovery_code(user, result.recovery_code)

A code works once: a second use, by an attacker who saw it over a shoulder, is refused. The QR code needs
``pip install "rational[twofactor]"`` (segno); everything else needs nothing more.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import logging
import secrets
import struct
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlencode

from .rendering.html import escape_attr
from .rendering.nodes import RawHTML
from .security import same_text
from .stores import KeyValueStore, claim_once, count_up, store_for

if TYPE_CHECKING:
    from .app import App
    from .session import Session

log = logging.getLogger("rational.twofactor")

PENDING_KEY = "rw.two_factor"  # the session's half-signed-in user
RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i: read aloud and typed by hand


def new_secret() -> str:
    """A new random secret, 160 bits in base32 (as authenticator apps take it), for one user."""
    return base64.b32encode(secrets.token_bytes(20)).decode()


def totp(secret: str, at: float | None = None, *, digits: int = 6, period: int = 30) -> str:
    """The code for ``secret`` at time ``at`` (default: now), as the authenticator app shows it."""
    return _code(_key(secret), int((time.time() if at is None else at) // period), digits)


def _key(secret: str) -> bytes:
    cleaned = secret.replace(" ", "").upper()
    try:
        return base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))
    except ValueError:
        raise ValueError("the secret is not base32 text, as new_secret() makes") from None


def _code(key: bytes, step: int, digits: int) -> str:
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    number = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**digits).zfill(digits)


def new_recovery_codes(count: int = 10) -> list[str]:
    """Codes to sign in with when the phone is lost, such as ``k7pm-x2qd-9fhw``. Show them to the user
    once and store only their :func:`hash_recovery_code`. Each has about 74 bits of randomness."""
    return [
        "-".join("".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(5)) for _ in range(3)) for _ in range(count)
    ]


def hash_recovery_code(code: str) -> str:
    """What to store for a recovery code. A fast hash is enough: the codes are long and random."""
    return hashlib.sha256(_normalized_recovery(code).encode()).hexdigest()


def _normalized_recovery(code: str) -> str:
    return "".join(ch for ch in code.lower() if ch.isalnum())


@dataclass(frozen=True)
class Verified:
    """A code that was right: whose it was and, if it was a recovery code, the hash to remove."""

    user_id: Any
    recovery_code: str | None = None


class TwoFactor:
    """Codes from an authenticator app as a second step of signing in.

    ``issuer`` names the site in the authenticator app (default: the app's title). ``window`` accepts codes
    from that many 30-second periods before and after now, for phones whose clock is a little off. A person
    has ``pending_ttl`` seconds and ``max_attempts`` tries to type a code after their password; then they
    start over. However often they do, one account gets ``attempts_per_hour`` codes checked an hour, so whoever
    has the password cannot try codes until one fits. ``store`` counts those tries and remembers used codes, so
    a code works once on every worker: it defaults to the
    app's persistent session store's, and to this process's memory without one.
    """

    digits = 6
    period = 30

    def __init__(
        self,
        app: App,
        *,
        issuer: str | None = None,
        window: int = 1,
        pending_ttl: float = 5 * 60,
        max_attempts: int = 5,
        attempts_per_hour: int = 20,
        store: KeyValueStore | None = None,
    ) -> None:
        self.app = app
        self.issuer = issuer or app.title
        self.window = window
        self.pending_ttl = pending_ttl
        self.max_attempts = max_attempts
        self.attempts_per_hour = attempts_per_hour
        self.store = store_for(app, store)

    new_secret = staticmethod(new_secret)

    # -- setting it up -------------------------------------------------------------------------------

    def setup_uri(self, secret: str, account: str) -> str:
        """The ``otpauth://`` address the QR code holds; ``account`` is how the app labels it (an email)."""
        label = quote(f"{self.issuer}:{account}", safe="@:")
        query = urlencode({"secret": secret, "issuer": self.issuer, "digits": self.digits, "period": self.period})
        return f"otpauth://totp/{label}?{query}"

    def qr_code(self, secret: str, account: str, *, size: int = 4, label: str = "QR code") -> RawHTML:
        """The setup address as a QR code (SVG) to scan with the authenticator app. Show ``secret`` beside
        it too, for people who type it in. ``size`` is the pixels of one square. Needs segno."""
        try:
            import segno
        except ImportError:  # pragma: no cover - depends on the environment
            raise ImportError('qr_code needs segno: pip install "rational[twofactor]"') from None
        out = io.BytesIO()
        segno.make(self.setup_uri(secret, account), error="m").save(
            out, kind="svg", xmldecl=False, scale=size, border=4, dark="#000", light="#fff"
        )
        svg = out.getvalue().decode()
        return RawHTML(svg.replace("<svg ", f'<svg role="img" aria-label="{escape_attr(label)}" ', 1))

    # -- checking a code -----------------------------------------------------------------------------

    async def verify(self, code: str, secret: str, *, user_id: Any, recovery: Sequence[str] = ()) -> Verified | None:
        """Whether ``code`` is right for ``secret`` now, or is one of the ``recovery`` code hashes.

        A code from the app is accepted once: the same code again, in its period, is refused. Past
        ``attempts_per_hour`` for this user every such code is refused. A recovery code, too long to guess,
        still works then; it is accepted once too, but only until you remove it from the user's list for good.
        """
        typed = "".join(code.split())
        if typed.isdigit() and len(typed) == self.digits:
            hour = int(time.time() // 3600)
            tries = f"rational:totp-tries:{user_id}:{hour}"
            if await count_up(self.store, tries, 3600, most=self.attempts_per_hour) > self.attempts_per_hour:
                log.warning("too many two-factor codes for user %s this hour: refusing them", user_id)
                return None
            key = _key(secret)
            now = int(time.time() // self.period)
            for step in range(now - self.window, now + self.window + 1):
                if same_text(_code(key, step, self.digits), typed):
                    ttl = self.period * (2 * self.window + 1)
                    if await claim_once(self.store, f"rational:totp:{user_id}:{step}", ttl):
                        return Verified(user_id)
                    return None  # already used
            return None
        hashed = hash_recovery_code(typed)
        match = next((stored for stored in recovery if same_text(stored, hashed)), None)
        if match is None or not await claim_once(self.store, f"rational:recovery:{user_id}:{match}", 24 * 60 * 60):
            return None  # wrong, or used a moment ago in another request, before the app removed it
        return Verified(user_id, recovery_code=match)

    # -- the second step of signing in ----------------------------------------------------------------

    def begin(self, session: Session, user_id: Any) -> None:
        """The password was right: remember ``user_id`` as half signed in, until :meth:`complete`.

        Like ``session.login``, this gives the session a new id."""
        session[PENDING_KEY] = {"user": user_id, "until": time.time() + self.pending_ttl, "tries": 0}
        session.rotated = True

    def pending(self, session: Session) -> Any | None:
        """The half-signed-in user's id, or ``None`` (nobody, too late or too many tries: sign in again)."""
        state = session.get(PENDING_KEY)
        if not isinstance(state, dict) or state.get("until", 0) < time.time() or state["tries"] >= self.max_attempts:
            return None
        return state["user"]

    async def complete(
        self, session: Session, code: str, secret: str, *, recovery: Sequence[str] = ()
    ) -> Verified | None:
        """Check the code of the half-signed-in user and, if it is right, sign them in (``session.login``).

        ``None`` when the code is wrong, and also when nobody is half signed in, the time is up or the tries
        are used up: :meth:`pending` then says ``None`` and the person must give their password again.
        """
        user_id = self.pending(session)
        if user_id is None:
            return None
        state = dict(session[PENDING_KEY])
        state["tries"] += 1
        session[PENDING_KEY] = state  # counted before checking, so parallel tries count too
        result = await self.verify(code, secret, user_id=user_id, recovery=recovery)
        if result is not None:
            del session[PENDING_KEY]
            session.login(user_id)
        return result

    def cancel(self, session: Session) -> None:
        """Forget the half-signed-in user (a "Back" or "Use another account" button)."""
        if PENDING_KEY in session:
            del session[PENDING_KEY]
