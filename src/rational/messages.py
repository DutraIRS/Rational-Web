"""The framework's own messages for visitors: one key and one English text each.

Every sentence Rational shows to a visitor (the validation summary, the expired-page notice, the 404
page, rate limits, the browser runtime's notices...) is listed in :data:`MESSAGES` under a key that
starts with ``rw.``. English is the default. An app that was given an :class:`~rational.i18n.I18n`
translates a message by defining its key in a catalog::

    I18n({"en": {}, "pt": {"rw.event.expired": "Esta página expirou"}})

A key the catalog does not define keeps its English text, and an app without ``I18n`` behaves as if
there were no catalogs at all. Messages meant for developers (exceptions, logs, ``--dev`` pages) are not
in this list: they stay in English.

Code makes a :class:`Message`, which is the English text (a ``str``) that also remembers its key. It
becomes the visitor's language where a response is built, with :meth:`~rational.context.Context.localize`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Self

if TYPE_CHECKING:
    from .context import Context
    from .i18n import I18n

PREFIX = "rw."
PYDANTIC_PREFIX = "rw.pydantic."

# key -> English text. {name} is a parameter; {count} also chooses the plural form (see rational.i18n).
MESSAGES: dict[str, str] = {
    # Forms and validation
    "rw.validation.summary": "Please correct the highlighted fields",
    "rw.accounts.password_too_short": "Use at least {count} characters",
    "rw.form.submit": "Submit",
    # Error pages and responses
    "rw.page.not_found": "Page not found",
    "rw.page.sign_in_required": "Please sign in to view this page",
    "rw.page.home_link": "Go to the home page",
    "rw.error.request_failed": "Request failed",
    "rw.error.unauthorized": "Authentication required",
    "rw.error.forbidden": "Not allowed",
    "rw.error.not_found": "Not found",
    "rw.error.timeout": "The request took too long",
    "rw.error.internal": "Something went wrong",
    "rw.error.server": "Internal Server Error",
    # Events
    "rw.event.expired": "This page expired",
    "rw.event.out_of_date": "The page is out of date",
    "rw.event.session_mismatch": "Session mismatch",
    "rw.error.csrf": "Invalid CSRF token",
    "rw.event.sign_in": "Please sign in to continue",
    "rw.event.too_large": "Event payload too large",
    "rw.event.too_many": "Too many events",
    "rw.event.stale_handler": "This part of the page changed; it has been refreshed",
    "rw.event.changed_elsewhere": "This page changed in another request; reload it before continuing",
    "rw.event.changed_on_server": "This page changed on another server; reload it before continuing",
    "rw.event.restarting": "The server is restarting",
    # Rate limits, bots and CAPTCHA
    "rw.rate_limit.retry": "Too many requests; try again in {count} s",
    "rw.bot.failed": "Something went wrong; please try again",
    "rw.bot.form_expired": "This form is too old; reload the page and try again",
    "rw.bot.honeypot_label": "Leave this empty",
    "rw.captcha.required": "Please confirm you are not a robot",
    "rw.captcha.unavailable": "The check could not be completed; please try again",
    # Sign-in and checkout
    "rw.signin.unknown_provider": "Unknown sign-in provider",
    "rw.signin.failed": "Could not sign in with {provider}; please try again",
    "rw.signin.invalid_link": "This sign-in link is not valid; please start again",
    "rw.signin.cancelled": "Sign-in was cancelled",
    "rw.signin.not_allowed": "This account cannot sign in here",
    "rw.checkout.invalid": "This checkout link is not valid or has expired",
    "rw.checkout.other_visitor": "This checkout link was made for another visitor",
    "rw.checkout.unavailable": "Checkout is not available right now; please try again",
    # WebSockets
    "rw.socket.rate_limited": "Too many messages",
    "rw.socket.too_large": "Message too large",
    "rw.socket.invalid": "Invalid message",
    # Uploads
    "rw.upload.too_large": "The file is too large (at most {size})",
    "rw.upload.type_not_accepted": "Files of type {type} are not accepted",
    "rw.upload.content_mismatch": "The file's content does not match its type",
    "rw.upload.not_stored": "The file could not be stored",
    "rw.upload.input_changed": "This file input changed; reload the page",
    # Components
    "rw.dialog.close": "Close",
    "rw.toast.dismiss": "Dismiss",
    "rw.suspense.failed": "Could not load this section.",
    "rw.choice.not_listed": "Choose one of the listed options.",
    "rw.text.too_long": "Use at most {count} characters.",
    "rw.date.required": "Choose a date.",
    "rw.date.invalid": "Enter a valid date.",
    "rw.date.too_early": "Choose a date on or after {date}.",
    "rw.date.too_late": "Choose a date on or before {date}.",
    "rw.grid.loading": "Loading…",
    "rw.grid.empty": "Nothing to show",
    "rw.grid.no_rows": "No rows",
    "rw.grid.no_rows_on_page": "No rows on page {page} of {pages}",
    "rw.grid.rows": "Rows {first} to {last} of {count}, page {page} of {pages}",
    "rw.grid.pages": "{caption}, pages",
    "rw.grid.previous": "Previous",
    "rw.grid.next": "Next",
    "rw.grid.select_row": "Select {row}",
    "rw.grid.select_all": "Select all rows on this page",
    "rw.boundary.failed": "This part of the page could not be shown.",
    # Passkeys (rational.passkeys): why a passkey could not be made or used
    "rw.passkey.cancelled": "The passkey was cancelled or timed out.",
    "rw.passkey.exists": "This device already has a passkey for your account.",
    "rw.passkey.unsupported": "This browser cannot use passkeys.",
    "rw.passkey.failed": "The passkey could not be used.",
    "rw.passkey.malformed": "The passkey's answer is malformed.",
    "rw.passkey.other_site": "This passkey is for another site.",
    "rw.passkey.not_verified": "The device did not check that it was you (fingerprint, face or PIN).",
    "rw.passkey.unsupported_key": "This kind of passkey is not supported.",
    "rw.passkey.expired": "This passkey request has expired; try again.",
    "rw.passkey.other_request": "This passkey request was for something else; try again.",
    "rw.passkey.used": "This passkey request was already used; try again.",
    "rw.passkey.unknown": "This passkey is not known here.",
    "rw.passkey.bad_signature": "The passkey's signature is not right.",
    "rw.passkey.other_account": "This passkey belongs to another account.",
    "rw.passkey.copied": "This passkey may have been copied; use another way to sign in.",
    # Web push (rational.notifications): why a device could not be subscribed
    "rw.push.blocked": "Notifications are blocked for this site.",
    "rw.push.unavailable": "Notifications are unavailable on this device.",
    # NotificationBell's name for screen readers, and the link in a notification's email
    "rw.notifications.label": "Notifications",
    "rw.notifications.unread": "Notifications, {count} unread",
    "rw.notifications.open": "Open in the app",
    # The page an installed app (Pwa) shows when the network cannot be reached
    "rw.pwa.offline": "You are offline",
    "rw.pwa.retry": "Try again",
    # {item} names the row a Move button moves: its item_label, or else rw.sortable.item
    "rw.sortable.item": "item {position}",
    "rw.sortable.move_up": "Move {item} up",
    "rw.sortable.move_down": "Move {item} down",
    # The admin panel (rational.admin). {name} is a model's label; {count} a number of rows.
    "rw.admin.title": "Admin",
    "rw.admin.rows": "Rows: {count}",
    "rw.admin.add": "Add a row",
    "rw.admin.new": "New {name}",
    "rw.admin.search": "Search the rows",
    "rw.admin.save": "Save",
    "rw.admin.saved": "Saved.",
    "rw.admin.not_saved": "Not saved: the database refused the change.",
    "rw.admin.not_deleted": "Not deleted: {count}. The database refused, perhaps because other data refers to it.",
    "rw.admin.delete": "Delete",
    "rw.admin.delete_selected": "Delete the selected rows",
    "rw.admin.confirm_delete": "Delete for good? This cannot be undone.",
    "rw.admin.deleted": "Rows deleted: {count}",
    "rw.admin.action_done": "Done.",
    "rw.admin.action_rows": "Ran on {count} rows",
    "rw.admin.back": "Back to the list",
    "rw.admin.empty": "No rows yet",
    # The admin panel's Diagrams page (rational.diagrams)
    "rw.admin.diagrams": "Diagrams",
    "rw.admin.erd": "Database tables",
    "rw.admin.uml": "Classes",
    "rw.admin.pages": "Pages",
    "rw.admin.components": "Components",
    "rw.admin.services": "Services",
    "rw.admin.names": "Only these names",
    "rw.admin.mermaid": "Mermaid source",
    "rw.admin.no_diagram": "Nothing to draw",
    "rw.admin.export_svg": "Export SVG",
    "rw.admin.export_mmd": "Export Mermaid",
    # The browser runtime (they travel in the page's manifest)
    "rw.browser.bad_response": "Unexpected response",
    "rw.browser.offline": "Could not reach the server",
    # What a screen reader hears about the list of a Combobox while the visitor types
    "rw.browser.no_results": "No results",
    "rw.browser.results": "{count} results available",
    "rw.browser.more_results": "Showing the first {count}; keep typing to narrow them",
    # What a screen reader hears during a drag made with the keyboard. {item} and {target} are the names of
    # the dragged element and of the drop target; {position} and {total} say which target of how many.
    "rw.browser.drag_picked_up": (
        "Picked up {item}. Use the arrow keys to choose where to drop it, Space or Enter to drop, Escape to cancel."
    ),
    "rw.browser.drag_over": "{target}, {position} of {total}",
    "rw.browser.drag_choose_first": "Choose a place to drop it first.",
    "rw.browser.drag_dropped": "Dropped {item} on {target}",
    "rw.browser.drag_cancelled": "Cancelled",
    "rw.browser.drag_item": "item",
    "rw.browser.drag_target": "drop target",
}

# The browser runtime's strings: the manifest carries the ones an app translated.
BROWSER_KEYS = tuple(key for key in MESSAGES if key.startswith("rw.browser."))
PLURAL_FORMS = ("zero", "one", "two", "few", "many", "other")

# Pydantic error types whose context holds the length that a plural form can follow.
_LENGTH_CONTEXT = {
    "string_too_short": "min_length",
    "string_too_long": "max_length",
    "too_short": "min_length",
    "too_long": "max_length",
}


class _Params(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _render(template: str, params: Mapping[str, Any]) -> str:
    try:
        return template.format_map(_Params(params))
    except (ValueError, IndexError, AttributeError):  # a stray brace in a text: show it unformatted
        return template


class Message(str):
    """An English text for visitors that remembers its ``key`` and ``params`` (a ``str`` in every other way).

    ``Message("rw.rate_limit.retry", count=30)`` is "Too many requests; try again in 30 s".
    Pass it wherever a message goes: an app with translations turns it into the visitor's language
    when the response is built (:meth:`~rational.context.Context.localize`).

    Raises:
        KeyError: ``key`` is not in :data:`MESSAGES`.
    """

    key: str
    params: dict[str, Any]

    def __new__(cls, key: str, /, **params: Any) -> Self:
        """The message for ``key`` with ``params`` filled in. Raises ``KeyError`` if ``key`` is unknown."""
        return cls.custom(key, MESSAGES[key], params)

    @classmethod
    def custom(cls, key: str, template: str, params: Mapping[str, Any]) -> Self:
        """A message with an English ``template`` of its own (Pydantic's, for one) under ``key``."""
        message = super().__new__(cls, _render(template, params))
        message.key = key
        message.params = dict(params)
        return message

    def __reduce__(self) -> tuple[Any, ...]:
        return str, (str(self),)  # copies and pickles are the plain English text


def pydantic_message(error: Mapping[str, Any]) -> Message:
    """The message for one item of ``ValidationError.errors()``.

    Its key is ``rw.pydantic.<error type>``, its parameters are the error's context (the limits, the
    expected values; never the input), and its English text is Pydantic's own.
    """
    kind = str(error["type"])
    params = {
        name: value if isinstance(value, str | int | float | bool | None) else str(value)
        for name, value in (error.get("ctx") or {}).items()
    }
    follows = _LENGTH_CONTEXT.get(kind)
    if follows is not None and isinstance(params.get(follows), int):
        params["count"] = params[follows]
    return Message.custom(PYDANTIC_PREFIX + kind, str(error["msg"]), params)


def localize(value: Any, context: Context | None) -> Any:
    """``value`` with every :class:`Message` in it (also inside lists and dicts) in the context's locale.

    Without ``context``, or when its app has no ``I18n``, ``value`` comes back unchanged.
    """
    app = None if context is None else context.app
    if context is None or app is None or app.i18n is None:
        return value
    return _localize(value, app.i18n, context.locale)


def _localize(value: Any, i18n: I18n, locale: str) -> Any:
    if isinstance(value, Message):
        found = i18n.lookup(locale, value.key, value.params)
        return value if found is None else found
    if isinstance(value, dict):
        return {key: _localize(item, i18n, locale) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_localize(item, i18n, locale) for item in value]
    return value


def render_text(key: str, **params: Any) -> str:
    """The message ``key`` for the page being rendered, in its visitor's language (for components)."""
    from ._tracking import current_frame

    frame = current_frame.get()
    message = Message(key, **params)
    return str(localize(message, frame.runtime.context if frame is not None else None))


def browser_strings(context: Context) -> dict[str, str]:
    """The browser runtime's strings that the app translated, by short name; ``{}`` without translations."""
    app = context.app
    if app is None or app.i18n is None:
        return {}
    found: dict[str, str] = {}
    for key in BROWSER_KEYS:
        found |= _browser_forms(app.i18n, context.locale, key)
    return {key.removeprefix("rw.browser."): text for key, text in found.items()}


def _browser_forms(i18n: I18n, locale: str, key: str) -> dict[str, str]:
    """The text of ``key``, or every plural form of one with a ``{count}``, from the first catalog that has it."""
    forms = [key, *(f"{key}.{form}" for form in PLURAL_FORMS)] if "{count}" in MESSAGES[key] else [key]
    for tag in i18n.chain(locale):
        found = {form: i18n.lookup(tag, form, {}) or "" for form in forms if form in i18n.catalogs[tag]}
        if found:
            return found
    return {}


def translation_bundle(app: Any, context: Context, modules: Iterable[Any]) -> dict[str, Any] | None:
    """What ``self.t()`` needs in the browser on a page with these client component ``modules``: the app's
    catalogs (``I18n.bundle``) and the English of the framework keys they name; ``None`` if none translates."""
    modules = [m for m in modules if m.translates]
    if not modules:
        return None
    bundle: dict[str, Any] = {"locale": "en", "default": "en", "all": False, "catalogs": {}}
    if app is not None and app.i18n is not None:
        bundle = app.i18n.bundle(context.locale)
    english = sorted({key for module in modules for key in module.english})
    bundle["english"] = {key: MESSAGES[key] for key in english}
    return bundle
