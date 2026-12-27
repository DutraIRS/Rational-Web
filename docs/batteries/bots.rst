Keeping bots out
================

Three tools from :mod:`rational.bots`, from least to most friction for people:

**Rate limits.** ``@limit("5/minute")`` caps how often one client may call an event handler, a
``@remote`` method or load a page (on the ``Page`` class). Past the limit the caller gets HTTP 429
with ``retry_after`` (and a ``Retry-After`` header, for pages and ``@remote`` methods). ``per="ip"`` (default), ``"user"`` (the signed-in user, else the IP) or
``"session"``. Rates read ``"100/hour"`` or ``"10/15 minutes"``. To count something else, such as the attempts on
one account from all addresses together, call ``await app.limiter.hit("sign-in", parse_rate("30/hour"),
self.context, key=email)`` in the handler; it raises the same error. Counts live in memory; on several
workers, share them: ``app.limiter = Limiter(RedisSessionDriver(url=...))``.

**Form checks.** Put :class:`~rational.bots.HumanCheck` in a form and ``@human`` on its submit
handler::

    from rational import Button, Component, Form, Input
    from rational.bots import HumanCheck, human, limit

    class Signup(Component):
        @human
        @limit("10/hour")
        async def create(self, form: SignupForm):
            ...

        def render(self):
            return Form(Input("Email", name="email"), HumanCheck(),
                        Button("Sign up", type="submit"), on_submit=self.create)

``HumanCheck`` adds a field people never see but form-filling bots do, and the signed time the
form was shown on this page view. ``@human`` refuses a submit that fills the trap, comes faster than
``app.min_form_seconds`` (2 s), comes from another page view or lacks the fields; the handler never
sees them.

**CAPTCHA.** For forms under real attack, add a challenge to every ``HumanCheck``::

    from rational.bots import Captcha

    Captcha(app, "turnstile", site_key=SITE_KEY, secret=SECRET_KEY)   # or "hcaptcha", "recaptcha"

Cloudflare Turnstile is free and asks most people nothing. The widget's script loads only on pages with a
``HumanCheck``, its origins are added to the Content-Security-Policy (other origins your app needs go in
``app.csp_sources``, by directive), and ``@human`` checks the answer with the provider before the handler runs; a
missing or wrong answer is refused as a ``captcha`` field error, and a notice at the bottom of the window says that
the form needs correcting. Widgets render when the page loads, so keep a CAPTCHA form on a page of its own rather than
revealing it later; client navigation loads such a page in full.
