<img src="https://raw.githubusercontent.com/DutraIRS/Rational-Web/main/docs/_static/logo.svg" alt="Rational Web logo: an owl" width="96" height="96">

# Rational Web

*Trying to make web development less irrational.*

[![PyPI](https://img.shields.io/pypi/v/rational.svg)](https://pypi.org/project/rational/)
[![Python](https://img.shields.io/pypi/pyversions/rational.svg)](https://pypi.org/project/rational/)
[![License: Unlicense](https://img.shields.io/badge/license-Unlicense-blue.svg)](https://github.com/DutraIRS/Rational-Web/blob/main/LICENSE)

Rational Web is a Python-first, object-oriented web framework. Pages, components, services
and models are Python objects. HTML, CSS and JavaScript still exist, but as implementation
details behind one consistent, typed, inspectable API. It is built on FastAPI, Pydantic and
(optionally) SQLAlchemy.

```python
from rational import App, Button, Column, Component, Page, State, Text

app = App()


class Counter(Component):
    count = State(0)

    def increment(self):
        self.count += 1

    def render(self):
        return Column(Text(f"Count: {self.count}"), Button("Increment", on_click=self.increment))


@app.page("/")
class Home(Page):
    def render(self):
        return Counter()


if __name__ == "__main__":
    app.run()
```

```console
$ pip install rational
$ python app.py --dev     # hot reload that keeps the page's state, live browser reload, readable errors
$ python app.py --prod    # production: pages at /, JSON API at /api, one origin
$ python app.py --export site/   # static pages as plain HTML, for any static host
```

> **Status: beta.** The architecture is implemented and tested end to end, including in real browsers. The public
> API is frozen: [what is stable](https://rational-web.readthedocs.io/en/latest/stability.html) says what that covers,
> and CI notices when it changes.

## Why

Full-stack Python today usually means two codebases: a Python API and a JavaScript front end,
glued together by hand-written fetch calls, duplicated validation and a build pipeline.
Rational Web keeps the whole application in Python **without pretending the browser isn't
there**:

- **Server-rendered first.** Every page is real HTML before any script runs. Static pages ship
  zero JavaScript (unless you turn on client-side navigation or `Pwa`). Interactive pages load a 23 KiB
  (gzipped) runtime that wires events and morphs updated HTML into place, preserving focus and typing.
- **Explicit boundaries.** Event handlers run on the server, unless you write a
  `ClientComponent`: then the same Python is compiled to JavaScript and runs in the browser, with
  no round trips. Only methods marked `@remote` become an HTTP API. Nothing is callable from the
  browser by accident.
- **Typed boundaries.** Path parameters, event payloads and API bodies are validated from your
  annotations by Pydantic. Invalid form input never reaches your handler and shows up next to
  the right field. Component prop annotations support static typing; runtime checks cover required
  and unexpected prop names.
- **Styles as values.** Immutable `Style` objects compile to deduplicated, hashed CSS classes,
  with theme tokens, pseudo-states, `@media` breakpoints and `@container` queries. You get no
  specificity wars, no class-name soup and no CSS injection.
- **Secure by default.** Escaped output, session-bound events, CSRF tokens, session rotation,
  rate and size limits, and an optional strict CSP (same-origin scripts only, nonced styles).

## Features

| | |
|---|---|
| Components | Props from annotations, `State` (component/page/session scope), keyed identity, async `mount()`/`render()` |
| Primitives | `Text`, `Heading`, `Button`, `Link`, `Image`, `Badge`, `Avatar`, `Modal`, `Tabs`, `Table`, `Toast`, `Menu`, `ModelForm`, `Row`/`Column`/`Stack`/`Grid`, `Card`, `Container`, `Form`, `Input`, `Textarea`, `Select`, `Checkbox`, `RadioGroup`, `DatePicker`, `Combobox`, `FileInput`, `DataGrid`, `VirtualList`, `SortableList`, `Suspense`, `ErrorBoundary`, semantic regions, `h()` for anything else |
| Events | `on_click`, `on_input` (debounced), `on_change`, `on_submit`, `on_enter`, `on_keydown`, `on_blur`, and pointer, hover, focus, key up, scroll, touch and drag-and-drop events with typed payloads; sync or async; lambdas capture values server-side |
| Forms | Pydantic validation from handler annotations; `FieldError` for business rules; messages shown under the right field |
| Local interactions | `js.confirm`, `js.toggle_class`, `js.set_attr`, `js.focus`, `js.set_theme`... run with no round trip |
| Styling | `Style` merging with `\|`, eight theme presets, light/dark/system, responsive breakpoints and container queries |
| Client side | `ClientComponent`: Python compiled to JavaScript, rendered by the server first; `@computed`, `@watch`, two-way `bind=`, `provide`/`inject`; DOM refs, browser APIs and npm modules |
| Backend | `Service` + `@remote` → typed JSON API under `/api`, interactive **Swagger UI** at `/api/docs`; async SQLAlchemy, `Repository`, `Socket` rooms |
| Accounts | Sessions safe across workers, scrypt passwords, JWT, signed and encrypted cookies, password reset, email verification, sign-in links, sign-in with Google, GitHub, Microsoft, Apple or any OpenID Connect provider, two-factor sign-in (TOTP), passkeys, roles and permissions |
| Production | Background jobs and schedules, email written as components, notifications (in-app, email, web push), file uploads and storage (local, S3), an admin panel generated from SQLAlchemy models, `@cached`, health checks and Prometheus metrics, SEO (sitemap, link previews, `hreflang`, JSON-LD), rate limits, form bot checks, CAPTCHA |
| Content and offline | Markdown collections with front matter as pages, installable progressive web apps with an offline page, translated framework messages, CLDR plurals, number and date formatting |
| Projects | `Router` (pages and services in their own modules, with prefixes) and a composition root in `app.py` |
| Developer experience | `--dev` hot reload on every OS that keeps the page's state, live browser reload, error pages that point at *your* line with hints, devtools for the component tree, state and updates, and a style builder that writes the `Style` of the element you pick |
| Deployment | `--prod`, `python -m rational`, any ASGI server, mountable under a sub-path, proxy-aware, static export with `--export` (keeps existing URLs, relative links) |
| Testing | `rational.testing.TestClient` drives pages by accessible name: `page.click("Save")` |

## Examples

Ten complete applications, each laid out like a real project (see [`examples/`](https://github.com/DutraIRS/Rational-Web/tree/main/examples/)):

| Example | What you'll learn |
|---|---|
| [hello](https://github.com/DutraIRS/Rational-Web/tree/main/examples/hello/) | The smallest app: pages, primitives, zero-JS output |
| [counter](https://github.com/DutraIRS/Rational-Web/tree/main/examples/counter/) | State, keys, events, debounced input |
| [media](https://github.com/DutraIRS/Rational-Web/tree/main/examples/media/) | Favicons, local and remote images, links, video and document embeds |
| [dashboard](https://github.com/DutraIRS/Rational-Web/tree/main/examples/dashboard/) | Breakpoints, container queries, fluid grids, no custom CSS |
| [cv-portfolio](https://github.com/DutraIRS/Rational-Web/tree/main/examples/cv-portfolio/) | Content as data, function components, a honeypot contact form |
| [todos](https://github.com/DutraIRS/Rational-Web/tree/main/examples/todos/) | Databases, services, per-user isolation, the JSON API |
| [blog](https://github.com/DutraIRS/Rational-Web/tree/main/examples/blog/) | Path parameters, safe rich text, a live-preview editor, RSS |
| [user-platform](https://github.com/DutraIRS/Rational-Web/tree/main/examples/user-platform/) | Password hashing, authenticators, `FieldError`, roles and an admin area |
| [marketplace](https://github.com/DutraIRS/Rational-Web/tree/main/examples/marketplace/) | A session cart shared across tabs, transactional checkout, payments with Stripe |
| [social-network](https://github.com/DutraIRS/Rational-Web/tree/main/examples/social-network/) | Follows, likes and timelines with a fixed number of queries |

```console
$ pip install "rational[db]"
$ cd examples/marketplace
$ python app.py --dev
```

## Documentation

The documentation is a Sphinx site in [`docs/`](https://github.com/DutraIRS/Rational-Web/tree/main/docs/), published online at
[rational-web.readthedocs.io](https://rational-web.readthedocs.io) and mirrored on
[GitHub Pages](https://dutrairs.github.io/Rational-Web/):

- **Tutorial:** build a guestbook step by step, from one file to a tested, deployed project. Every
  step is a runnable file, executed by the test suite.
- **Examples:** a file-by-file walkthrough of all ten examples.
- **Guide:** components, styling, services and the API, project structure, running and deploying,
  security, testing.
- **Background and reference:** the design record, benchmarks and the full API reference.

Preview it locally, rebuilding as you edit:

```console
$ pip install -e ".[docs]"
$ sphinx-autobuild docs docs/_build/html      # then open http://127.0.0.1:8000
```

Both hosts build from this repository. The `Docs` GitHub Actions workflow builds the site with
warnings as errors and deploys it to GitHub Pages, and `.readthedocs.yaml` configures Read the Docs.

## Benchmarks

Is it blazingly fast? It's Python, so not in the Rust or Go sense. It is built so that the
framework is never the bottleneck of a typical page, and so that the browser does very little
work. The numbers below are measured, not claimed: run `python benchmarks/run.py` to
reproduce them.

These are full requests through the ASGI stack in-process (routing, rendering, CSS compilation,
sessions, JSON) on **one CPU core**, with no network. The baseline is plain FastAPI returning
an equivalent *pre-built* HTML string. Measured with version 0.7.0b2 on
Python 3.14.7, Windows 11, Intel Core (Tiger Lake).

| Scenario | Requests/s | p50 | p95 |
|---|---:|---:|---:|
| FastAPI baseline: prebuilt HTML string | 2,713 | 0.35 ms | 0.46 ms |
| **Rational: static page** | 1,589 | 0.59 ms | 0.88 ms |
| **Rational: interactive page** (counter) | 1,187 | 0.79 ms | 1.08 ms |
| **Rational: event round trip** (click → patch) | 1,192 | 0.81 ms | 1.03 ms |
| Rational: 100-row styled table page | 355 | 2.68 ms | 3.86 ms |

| Size | gzip |
|---|---:|
| `runtime.js` (interactive pages only, cached) | 24.0 KiB |
| `islands.js` (pages with client components only, cached) | 13.5 KiB |
| Theme CSS (immutable, cached) | 2.2 KiB |
| A click's response | 0.1 KiB |

- A static page keeps almost 60% of raw FastAPI throughput while rendering components and
  compiling CSS.
- An interaction costs about 1 ms of server time, so network latency dominates.
- Rendering costs about 6 µs per element, so pages with thousands of rows should paginate.

See [docs/benchmarks.rst](https://github.com/DutraIRS/Rational-Web/blob/main/docs/benchmarks.rst) for the method and the micro-benchmarks.

## Manifesto

1. **Python is the interface; the web platform is the implementation.** We don't hide HTML,
   CSS, JavaScript or HTTP. We give them one coherent, typed front door.
2. **The network is a boundary, not a detail.** Where code runs must always be obvious. Nothing
   crosses the wire unless you said so.
3. **HTML first.** A page should be useful before a single script runs. JavaScript is an
   enhancement, measured in kilobytes.
4. **Secure is the default, not a setting.** Escaping, CSRF, validation and isolation are on
   before you know you need them.
5. **Values over magic.** Styles are immutable values, render output is plain data, and state
   changes are explicit. What happens can be inspected.
6. **Composition over inheritance.** Small pieces combine: `Style | Style`, components in
   components, services in services.
7. **Escape hatches, always.** Raw CSS, raw HTML, FastAPI routes, SQLAlchemy queries and
   custom JavaScript are always available. The framework should never trap you.
8. **Measure, don't claim.** Performance, accessibility and security are tested, not
   asserted.

## Roadmap

**0.1: foundation**
- [x] Component model, `State` scopes, dependency tracking, keyed identity
- [x] Safe HTML IR and serializer, typed `Style` compiler, four themes, responsive variants
- [x] HTTP event protocol with morph patches, CSRF, session binding, validation, rate limits
- [x] Services with `@remote` → typed JSON API, async SQLAlchemy integration
- [x] `--dev` (hot reload, live reload, readable errors) and `--prod` modes
- [x] `Router` for multi-file projects; Swagger UI that works with sessions and CSRF
- [x] Test client, Playwright browser tests, benchmarks
- [x] Sphinx documentation with a step-by-step tutorial and ten example projects

**0.2: interactivity**
- [x] WebSocket transport for server push (opt-in; events stay on HTTP `POST`)
  (server push over SSE, page-scoped background tasks and live cross-tab session sync have landed)
- [x] Client-side navigation between pages, with no full reload (`App(client_nav=True)`)
- [x] Finer-grained server diffs (text and attribute patches)
- [x] More components: `Modal`, `Tabs`, `Table`, `Toast`, `Menu`, with keyboard support for tabs and menus
- [x] Pluggable session store: `PersistentSessionStore` with a Redis driver (logins and API work on
      any worker and survive restarts), and resumable pages, so interactive pages work on several
      workers without sticky routing

**0.3: productivity**
- [x] `rational new` project scaffolding
- [x] Alembic migration workflow
- [x] Structured logging and request telemetry (`app.logging`): request IDs, event timing,
      slow-render tracing, standard-library logs + optional OpenTelemetry spans
- [x] Streaming SSR and loading states (via `Suspense` and the push stream)
- [x] Form helpers bound to Pydantic models (`ModelForm`)
- [x] Internationalization
- [x] Optional Bootstrap and Tailwind adapters

**0.4: client side and production batteries**
- [x] Client components: Python compiled to JavaScript, rendered by the server first, hydrated in the browser
- [x] `@computed`, `@watch`, two-way `bind=`, `provide`/`inject`, view transitions
- [x] Passwords, JSON Web Tokens, signing and encryption (`rational.security`), app cookies
- [x] `Repository` for typed CRUD and pagination; `Socket` classes with rooms across workers
- [x] Static sites that keep existing URLs and markup: `.html` routes, `paths=` for parameter
      routes, relative export, per-page `lang`/`dir`/head markup, `theme=None`
- [x] Email: `Mailer` (SMTP, HTTP providers), emails written as components, captured in tests
- [x] Background jobs and scheduled tasks with retries
- [x] Password recovery, email verification and magic-link sign-in
- [x] SEO: `sitemap.xml`, `robots.txt`, canonical URLs, Open Graph, JSON-LD, `hreflang`
- [x] Bot protection: honeypot, form timing, rate limits for pages and `@remote` methods
- [x] CAPTCHA field: Cloudflare Turnstile, hCaptcha, reCAPTCHA
- [x] Sign-in with Google, GitHub, Microsoft and any OpenID Connect provider
- [x] Sign in with Apple (form-post callback, signed client secret)
- [x] Stripe: Checkout, customer portal and signed webhooks, without the SDK
- [x] Error hook (`app.on_error`) for Sentry and similar, covering pages, events, `@remote` and jobs
- [x] Secret-key rotation: sign with the newest key, accept the older ones
- [x] Per-page HTTP control: status codes, `Cache-Control`, `ETag`
- [x] CSRF tokens for client components on cached, session-less pages
- [x] Page state kept in the URL query (search pages), restored with snapshots
- [x] Snapshot restore that checks saved state against the deployed components, else reloads cleanly
- [x] Postgres session driver (any SQL database through SQLAlchemy)

**0.5: the same on Linux, Windows and macOS**
- [x] The whole framework and every example run end to end on Debian 13 and Windows 11
- [x] Stopping is immediate with live pages open, and `on_shutdown` hooks always run (`--dev` on
      Windows included)
- [x] `--root-path` and mounted apps prefix the app's own links, client components and favicon
- [x] Database and Redis connections survive a server restart
- [x] Socket rooms and live sessions across forked workers (`gunicorn --preload`)
- [x] `--dev` warns about static URLs whose capitals differ from the file's (a 404 on Linux)

**0.6: more batteries**
- [x] File uploads and storage (local, S3-compatible), with size and type checks
- [x] Admin panel generated from SQLAlchemy models
- [x] Two-factor sign-in (TOTP)
- [x] Passkeys
- [x] Roles and permissions
- [x] Caching (`@cached`, memory or Redis)
- [x] Health checks and Prometheus metrics
- [x] Content collections: Markdown with front matter as pages
- [x] Notifications: in-app, email and web push
- [x] Translatable framework messages (validation summary, expired page, 404, rate limits)
- [x] Plurals and ordinals by each language's rules (CLDR), and number and date formatting
- [x] Progressive web apps (manifest, offline service worker)
- [x] More events: pointer, hover, focus, key up, scroll, touch, drag and drop
- [x] Error boundaries: a part of the page that fails shows a fallback, not an error page
- [x] Client components: DOM refs, browser APIs and JavaScript modules from npm
- [x] More components: radio group, date picker, combobox, data grid, virtual lists, sortable lists
- [x] Devtools: the component tree, state and patches of a page, in `--dev`
- [x] Hot reload that keeps the page's state
- [x] A PostgreSQL bus (`LISTEN`/`NOTIFY`), so several workers need only the database
- [x] CI runs several workers against a real Redis, and builds and starts the Docker recipe
- [x] Page views that cannot pile up: a quota per address, page snapshots deleted once nothing can use
      them, and a bounded amount of memory per page view
- [x] Personal pages kept out of shared caches (`private`), and `no-store` on `@remote` responses
- [x] Account-link tokens and OAuth codes kept out of the access log; the API docs page loads its scripts
      with integrity hashes
- [x] A docstring on every public name, checked by ruff
- [x] Docs: one learning path, every `App` argument and CLI flag, an upgrading page, how-to guides, a
      troubleshooting page and a "How it works" page

**0.6.1 and 0.6.2: the admin panel, polished, and more for client components**
- [x] Every model in the admin panel saves (handlers made by one factory validate their own payload)
- [x] Admin pages keep off the window's edges
- [x] An admin panel redesign: a top bar with the current model, cards per model, a tidier list,
      new and edit pages
- [x] ERD of the SQLAlchemy models, exported as Mermaid and SVG (`--diagrams`)
- [x] UML of pages, components and services, filtered to what you choose
- [x] A "Diagrams" page in the admin panel, with the same filters and Export SVG / Mermaid buttons
- [x] `self.t()` in client components, translated in the browser; `I18n(browser="all")` sends every language
- [x] `SortableList` inside client components, reordered in the browser
- [x] Pages whose buttons only run in the browser (`js.*`) keep no view on the server and export

**0.7: attacked, then hardened**
- [x] A security review of the framework from the attacker's side: every finding fixed, each with a test
- [x] Faster updates of large lists and of pages with many components
- [x] HSTS (`App(hsts=...)`), and short secret keys refused
- [x] Admin pages of your own (`@admin.page`), next to the generated ones
- [x] `js.*` operations in client components with values known only in the browser
- [x] A click never runs for another row ([#41](https://github.com/DutraIRS/Rational-Web/issues/41)), and a form cannot send a choice that the page did not offer ([#42](https://github.com/DutraIRS/Rational-Web/issues/42))
- [x] `@remote` methods say what they return, and send nothing else ([#43](https://github.com/DutraIRS/Rational-Web/issues/43))
- [x] Lowest accepted versions without known vulnerabilities, tested in CI ([#44](https://github.com/DutraIRS/Rational-Web/issues/44))
- [x] An event that fails tells the visitor, in a notice that screen readers announce
- [x] Payments with Stripe in the marketplace example, run against Stripe's test mode
- [x] An `eink` theme, and themes with CSS rules of their own

**0.8: styles you can see** *(0.8.2b1 is the current release, a beta)*
- [x] A style builder in `--dev`: change an element on the page and copy the code of its `Style`
- [x] An `8bit` and a `vaporwave` theme, and a gallery of all themes and components in the docs
- [x] Fonts of your own, without a stylesheet ([#73](https://github.com/DutraIRS/Rational-Web/issues/73))
- [x] Every text of the framework for visitors can be translated, what a screen reader hears included
- [x] Heard with VoiceOver in Safari itself
- [x] A deployment guide for AWS, Azure and Google Cloud

**1.0: stability**
- [x] A record of the public API that CI compares, and a deprecation policy
- [x] A beta in which the API no longer changes ([#45](https://github.com/DutraIRS/Rational-Web/issues/45))
- [x] Accessibility checked by axe-core in every theme, with forced colors, zoom, reduced motion and the keyboard
- [x] Heard with real screen readers, NVDA and VoiceOver, driven by a program ([#46](https://github.com/DutraIRS/Rational-Web/issues/46))
- [x] Browser matrix in CI (Chromium, Firefox, WebKit)
- [x] A load script (`benchmarks/load.py`)
- [x] Load tests of the whole documented setup: nginx, several workers, Redis and PostgreSQL ([#47](https://github.com/DutraIRS/Rational-Web/issues/47))
- [ ] Independent security review of a real app ([#48](https://github.com/DutraIRS/Rational-Web/issues/48))
- [x] Tested against the real Stripe, in test mode ([#51](https://github.com/DutraIRS/Rational-Web/issues/51))
- [ ] Tested against the real services: sign-in with Google, GitHub and Microsoft ([#49](https://github.com/DutraIRS/Rational-Web/issues/49)) and Apple ([#50](https://github.com/DutraIRS/Rational-Web/issues/50)),
      and AWS S3 ([#52](https://github.com/DutraIRS/Rational-Web/issues/52)). They need accounts and keys

**After 1.0**
- [ ] Mobile shells for iOS and Android (Apple's developer account costs $99 a year, Google Play $25 once)

Have an idea? Open an issue. The roadmap is a conversation.

## Contributing

```console
git clone https://github.com/DutraIRS/Rational-Web.git
cd Rational-Web
python -m venv .venv
. .venv/bin/activate                                  # Windows: .venv\Scripts\activate
pip install -e ".[dev,docs,browser]"
pytest                                                # browser tests run if Chromium is available
ruff check . && ruff format --check . && mypy
```

See [CONTRIBUTING.md](https://github.com/DutraIRS/Rational-Web/blob/main/CONTRIBUTING.md). Report security issues privately as described in
[SECURITY.md](https://github.com/DutraIRS/Rational-Web/blob/main/SECURITY.md).

## Sponsor

Rational Web is free, public-domain software built in the open. If it saves you time, or you
want to see the roadmap happen sooner, please consider sponsoring:

- **Ko-fi:** https://ko-fi.com/dutrairs
- **Companies:** sponsorship can fund a specific roadmap item. Get in touch through GitHub.

Sponsors are thanked in the release notes. Thank you for helping keep web development
rational. ❤️

## License

Public domain, under the [Unlicense](https://github.com/DutraIRS/Rational-Web/blob/main/LICENSE).
