"""Passkeys in a real browser: Chromium's virtual authenticator makes one, then signs in with it."""

import pytest

pytest.importorskip("cryptography")

from rational import App, Column, Page, State, Text
from rational.passkeys import PasskeyError, Passkeys
from tests.browser._support import collect_errors, serve

pytestmark = pytest.mark.browser

KEYS = {}  # credential id -> Passkey: the app's database
COUNT_ABOVE = (
    r"n => { const m = /count (\d+)$/.exec(document.getElementById('message').textContent); return m && +m[1] > n; }"
)


@pytest.fixture(scope="module")
def url():
    app = App(title="Shop", secret_key="k" * 32)
    passkeys = Passkeys(app, origin="http://localhost")  # the port is known once the server runs

    @app.page("/")
    class Home(Page):
        message = State("")

        async def added(self, response: dict):
            try:
                key = await passkeys.verify_registration(response, user_id=42)
            except PasskeyError as e:
                self.message = f"Error: {e}"
                return
            KEYS[key.credential_id] = key
            self.message = "Passkey added"

        async def signed_in(self, response: dict):
            key = KEYS.get(passkeys.credential_id(response))
            try:
                count = await passkeys.verify_sign_in(response, key)
            except PasskeyError as e:
                self.message = f"Error: {e}"
                return
            self.context.session.login(key.user_id)
            self.message = f"Signed in as {key.user_id}, count {count}"

        def render(self):
            return Column(
                passkeys.register_button("Add a passkey", user_id=42, user_name="ada", on_passkey=self.added),
                passkeys.sign_in_button("Sign in with a passkey", on_passkey=self.signed_in),
                Text(self.message, id="message"),
            )

    server, thread, address = serve(app)
    local = address.replace("127.0.0.1", "localhost")  # browsers refuse passkeys on an IP address
    passkeys.origins = (local,)
    yield local
    server.should_exit = True
    thread.join(timeout=5)


def test_a_passkey_is_made_and_signs_in(browser, url):
    if browser.browser_type.name != "chromium":
        pytest.skip("the virtual authenticator is a Chromium DevTools feature")
    context = browser.new_context()
    page = context.new_page()
    errors = collect_errors(page)
    cdp = context.new_cdp_session(page)
    cdp.send("WebAuthn.enable")
    options = {"protocol": "ctap2", "transport": "internal", "hasResidentKey": True, "hasUserVerification": True}
    cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {**options, "isUserVerified": True}})
    page.goto(url)
    page.wait_for_function("window.rational !== undefined")
    page.get_by_role("button", name="Add a passkey").click()
    page.wait_for_selector("text=Passkey added")
    page.get_by_role("button", name="Sign in with a passkey").click()
    page.wait_for_selector("text=Signed in as 42")
    assert len(KEYS) == 1
    first = int(page.locator("#message").text_content().rsplit(" ", 1)[1])
    # the new render has a new challenge: a second sign-in works too, and the device's counter went up
    page.get_by_role("button", name="Sign in with a passkey").click()
    page.wait_for_function(COUNT_ABOVE, arg=first)
    assert errors == []
    context.close()


def test_a_cancelled_dialog_says_so(browser, url):
    if browser.browser_type.name != "chromium":
        pytest.skip("the virtual authenticator is a Chromium DevTools feature")
    context = browser.new_context()
    page = context.new_page()
    cdp = context.new_cdp_session(page)
    cdp.send("WebAuthn.enable")
    options = {"protocol": "ctap2", "transport": "internal", "hasResidentKey": True, "hasUserVerification": True}
    cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {**options, "isUserVerified": False}})
    page.goto(url)
    page.wait_for_function("window.rational !== undefined")
    page.get_by_role("button", name="Add a passkey").click()
    page.wait_for_selector("text=Error:")
    assert "Error:" in page.locator("#message").text_content()
    context.close()
