# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/) (before 0.7.0b2, minor versions could break the API).

## [Unreleased]

## [0.8.2b1] - 2026-12-29

A page from before a deploy no longer shows blanks where its client components should be. An app needs no change.

### Fixed
- A page that a browser or a CDN kept from before a deploy asked for component scripts that the deploy had deleted, and showed
  nothing in their place (#79). It is now loaded again, once, which brings the new scripts. If that does not help, the console
  names the components and the scripts, and the document gets an `rw:error` event with the code `script_missing`.
- With several workers, or after a restart, a worker answered 404 for the script of a client component that it had not rendered
  yet itself, with the same blanks. It now compiles the component when a browser asks for its script.

### Changed
- `aws/release-front.sh` in the deployment guide keeps the component scripts of earlier releases.

## [0.8.1b1] - 2026-12-29

The values that a class gives to its props are used everywhere, and `Seo` says when a page changed and what it is. An app needs no
change; one with a value that had no effect will now see it (see "Version 0.8.1b1" in the upgrade guide).

### Added
- `Seo(app, ..., last_change=function)`: when each page last changed, as `<lastmod>` in the sitemap. The function gets the
  URL and returns a `date`, a `datetime` or `None`, and may be `async` (#77).
- `Page.og_type` says what a page is, such as `"article"`; it was always `website`. An article also takes `published_time` and
  `modified_time` (#77).

### Fixed
- A subclass that set an inherited prop without repeating its annotation (`heading = "Posts"`) kept the default of its base
  class, and nothing said so (#76). The value is now the default, also for a prop that was required, and also from a mixin.
- A client component that another client component creates in the browser had `None` in every prop that was left out, whatever
  its default.

## [0.8.0b1] - 2026-12-29

A style builder in the browser, two new themes, docs with pictures, and a fix for apps that run with FastAPI 0.170 or later. An
app needs no change; one that gave a component a `padding` that did nothing will now see it (see "Version 0.8.0b1" in the
upgrade guide). The tag `v0.7.0b3` was not published: its changes are here.

### Added
- A style builder, in the devtools panel of `--dev`: pick an element of the page, change its options and see them at once,
  and *Save* writes the Python code of its `Style`. It knows the theme's tokens, states such as `hover`, and the widths
  of windows and containers. The panel is now on every page, also one without events, stays after client-side navigation,
  and can move to the left.
- Two theme presets. `8bit` (`rational.styling.theme.EIGHT_BIT`) is a home console of the eighties: hard pixel frames,
  buttons as blocks and an energy bar for progress. `vaporwave` (`rational.styling.theme.VAPORWAVE`) is pink and cyan,
  pastel in light and neon in dark: a striped sun behind a grid, and title bars on cards and dialogs. Both use fonts of
  the visitor's system.
- Cards with a `title` and dialogs have the attribute `data-rw-titled`, for the CSS of themes.
- The docs show what the code makes. New pages: a theme gallery, with every preset in light and dark, and a component
  gallery, with every component that has a look and its code. The styling page has a picture of each colour, size,
  corner and shadow, and the quickstart, the tutorial and the crash courses show the page that their code makes. The
  previews are drawn by Rational Web when the docs are built, and a menu changes the theme of most of them.
- A deployment guide: one server, serverless, static pages with an API, an installable app, and Docker on a machine, each
  on AWS, Azure and Google Cloud, with the scripts, the databases, Redis and secrets, and GitHub Actions that deploy after
  every push. How-to pages for MongoDB, Kafka and GraphQL.
- Every statement in the docs was checked against the code, and about a hundred were corrected: among them how long a
  session lasts, the size of the browser scripts, and what the network answers when a role is missing.
- `App(fonts=[FontFace("Vollkorn", "/static/fonts/vollkorn.woff2", weight="400 900")])` says where the file of a font is, so
  that `Theme(fonts=...)` and `Style(font_family=...)` can name it. Before, that took a stylesheet (#73).
- The errors of a `DatePicker` (`rw.date.*`) and what a `Combobox` tells screen readers about its list
  (`rw.browser.results`, `no_results` and `more_results`, with plural forms) can be translated. They were always English.

### Fixed
- With FastAPI 0.170 or later, a `HEAD` request ran the handler of an `@app.endpoint` that lists only `GET`, so a mail
  scanner that looked at a link could confirm or cancel something. The same was true of the sign-in with a provider, the
  Stripe checkout, the metrics, and routes added to `app.fastapi`. They answer 405 again, as with earlier versions.
  Routes of an `APIRouter` of your own, included in `app.fastapi`, follow FastAPI.
- In `a | b` of two styles, a shorthand in `b` did not replace its parts in `a`: `Button("Save", style=Style(padding="4px 8px"))`
  kept the button's own padding (#71). It does now, for `padding`, `margin`, `gap`, `border`, `overflow`, `inset` and
  `layout`. Within one style the part still wins, and now `top` also wins over `inset`.
- In a client component, `h("p", style=A if self.on else B)` did not compile (#70).
- A method given to a client component as a callback got only the first argument of a call (#74). A lambda whose
  parameters all have defaults, given as a callback and used as an event handler, got the event's value in the first.
- The static export reported a route with an empty `paths=` as one without `paths=` (#72).
- What VoiceOver says, found by listening to it in Safari itself:
  - After a full page load it often said nothing, for instance after signing up. In Safari the browser runtime now
    gives the focus to the title, in an invisible line above the page, unless an element has the focus. Tab still begins
    at the first element.
  - When a `Menu` opened, the name of its first item was cut off by the name of the button. The focus now moves to the
    item a quarter of a second later. A key pressed before that goes to the item.
  - The runtime's own region for announcements has no `role="status"` any more, only `aria-live`, so a status of your own
    is the only one on the page.

## [0.7.0b2] - 2026-12-25

The API of 1.0, tried under load, with screen readers and against the real Stripe. An app needs no change; a test that finds a
toast by its role may (see "Version 0.7.0b2" in the upgrade guide).

### Changed
- **The public API is frozen** (issue #45): 1.0 will have the one of this version. "What is stable" in the docs says
  what that covers. The API reference no longer shows some 170 methods that only the framework calls, such as
  `Context.release_request()` or `Pwa.worker_config()`. They work as before, but are not part of the promise.

### Added
- "How many workers, how much memory" in the docs, and how to restart them without a gap: one after the other, with
  `max_fails=0` in nginx. They come from `benchmarks/production.py`, a load test of the whole setup (nginx, several workers,
  Redis, PostgreSQL) that the workflow "Load test" runs (#47).
- Tests with real screen readers, NVDA on Windows and VoiceOver on macOS: the workflow "Screen readers" (#46).
- Our calls to Stripe are checked against Stripe's own description of its API on every change, and a workflow started by
  hand tries them on the real one, in test mode (#51).

### Fixed
- Many visitors at one moment ran out of connections to Redis: a request failed with "Too many connections", or a page's
  snapshot was lost. The Redis session store, bus and job store, when made from a URL, now open at most 50 connections
  each (`?max_connections=` in the URL changes that) and wait for a free one. A client that you make yourself keeps its
  own pool: give it redis-py's `BlockingConnectionPool`.
- A browser that left while its WebSocket was being let in put an error in the log, and its page kept a subscription that
  nobody read.
- What a screen reader is told (#46), found by listening to NVDA and VoiceOver:
  - A row of a `SortableList` without `item_label` was "item 1", whatever it showed. It is now read by its content, and
    so are its Move buttons.
  - A Move button that has nowhere to go stays focusable (`aria-disabled`, not `disabled`). Who moved a row to the top with
    the keyboard lost their place on the page.
  - After client-side navigation, the title of the new page is read, not only "main".
  - The first message of a keyboard drag ("Picked up ...") was not read out.
  - VoiceOver read no `Toast`. A toast had `role="status"` inside `Toasts`, which is a live region already; now only a
    `danger` toast has a role (`alert`). A test that looks for a toast by the role `status` has to look for its text.
  - The admin panel's "Saved." and "Rows deleted" came together with their live region, so not every reader said them.
- Emails came out as one line in Gmail, which keeps `display:flex` and drops `flex-direction`, `gap` and
  `padding-inline` (#64). A `Column` is now written as blocks below each other, a `Row` as a table with one line (or as
  blocks beside each other, with `wrap=True`), and paddings in the form that every mail client reads. This affected all
  messages of `Accounts`.
- Pages, `@remote(method="GET")` methods, `/sitemap.xml`, `/robots.txt` and the framework's scripts answer `HEAD`
  (issue #63) with the status and headers of `GET`. They answered 405, so an uptime monitor or a link checker took a
  working site for a broken one. A `HEAD` request renders the page, but keeps no page view and starts no session.
  Routes of your own (`@app.endpoint`) answer it only if `methods=` lists it.

## [0.7.0b1] - 2026-12-24

The first beta. It also fixes a leak in 0.7.0a1 and older: see the first entry under Security. Five changes can stop an
app or a test that worked before. See "Version 0.7.0b1" in the upgrade guide.

### Security
- **A client component's `self.remote(...)` keeps to the return type of its method during the first render too.** The
  endpoint left out what the annotation hides, but on the server's first render the whole object went into the
  page's HTML: `-> PublicUser` on a method that returned a `User` put the password hash in the page source.
  **Affects 0.7.0a1 and older**, for client components that call a remote method in `mount()` and keep the result in
  a `State`.
- **A `@remote` method without a return type is refused** when the service is registered. It sent every field of
  what it returned (#43).
- **A form cannot send a choice that the page did not offer.** The options of `Select`, `RadioGroup`,
  `CheckboxGroup` and `Combobox` are checked before the submit handler runs, and those of `Select` also for
  `on_change=` and `bind=`. `any_value=True` turns it off for a control whose options a script changes (#42).
- **A click never runs for another row.** Rows without `key=` were known by their position, so a double click on
  "Delete" could delete two of them. An event now runs the function it was sent for, on the row that its handler
  captured, or nothing. In `--dev`, a list whose rows cannot be told apart is named when it changes (#41).
- **The lowest versions the package accepts have no known vulnerabilities**: FastAPI 0.133, Starlette 1.3.1,
  pydantic 2.7, cryptography 50 and httpx2 2.12. CI installs exactly those, runs every test and audits them (#44).

### Added
- `App(root_style=Style(...))` and `Page.root_style` style the page itself: its background, or a font size that
  everything follows (#54).
- An `eink` theme preset (`App(theme="eink")`, `rational.styling.theme.EINK`): black and white only, with lines, inverted
  choices and heavy frames in place of colors, shadows and motion. Light, and dark as its negative.
- `Theme(rules=...)`: a theme's own CSS, after the base styles. Buttons, badges, links and selected grid rows have a
  `data-rw-*` attribute that it can use.
- `Card(title_level=2)`: which heading a card's title is. It was always an `<h3>`, which skips a level right under the
  page's `<h1>` (#46).
- "Accessibility" in the docs: what the components do, what was tested and what was not. CI now runs axe-core over every
  component in every theme, the admin panel, sign-in and the examples, and tests forced colors, 400% zoom, reduced motion
  and the keyboard (#46).
- `benchmarks/load.py`: how long visitors wait when many of them use an app at once, over real HTTP, and how much
  memory their pages take. For an app of its own or for yours (#47).
- "What is stable" in the docs: which names and behaviour 1.0 will keep, and how something is deprecated. CI now
  notices when a public name or argument changes (#45).
- `Stripe(api_version="...")` (issue #55): the version of Stripe's API to ask for, sent with every call. Without it
  the account's default decides which parameters are accepted, so the same code works on one account and fails on
  another.
- `Stripe.request(..., idempotency_key="refund-order-7")`, also on `checkout()` and `portal()` (issue #56): a call
  that is sent again after a lost answer is done once.
- The marketplace example takes payments with Stripe Checkout: an order waits with its stock set aside, the webhook
  confirms it, and an order that is not paid in time gives its stock back, also when the server stopped before its
  payment page was made. Without Stripe's keys it works as before.

### Changed
- A link inside a paragraph is underlined, so it does not depend on its color alone. Error text, muted text and badges
  are a little darker in `modern`, `retro` and `soft`, and a selected grid row is a little paler, so that everything is
  readable (4.5:1) wherever it stands (#46).
- `rational[testing]` installs `httpx2` only. Add `httpx` yourself if your tests import it.
- **An event that fails tells the visitor** (issue #57). When a handler raised, a rate limit refused it or the server
  could not be reached, the page did nothing at all: the message only went out as an `rw:error` or `rw:offline`
  event. The browser runtime now shows it in a notice at the bottom of the window, announced to screen readers,
  unless a form field or a file's line already says it. To show it in your own way, call `event.preventDefault()`
  in your listener. The second click of a double click, on something that the first one removed, stays quiet.

### Fixed
- With the system's high-contrast colors (Windows contrast themes), the chosen tab, the chosen option of a `Combobox` and
  the loading bar can be seen (#46).
- An error in a client component is reported as `rw:error` also when a script called the method or lambda: a listener
  given to `addEventListener`, a "selected" callback of a map (#61). It was only an unhandled rejection in the console.
- In a client component, `removeEventListener("scroll", self.scrolled)` removes the listener. `self.scrolled` was another
  function each time, so it stayed.
- With `App(client_nav=True)`, a click on a Stripe checkout link no longer leaves a 503 in the log (issue #58).
- `navigate()` and `run_js()` called from a background task reach the browser at once (issue #60). They waited for
  the next `State` change, which may never come.
- Two `TestClient`s open at once on an app with `Jobs` no longer hang when the second one closes.
- The marketplace example locks the products of an order while it checks their stock. On PostgreSQL two customers
  could both buy the last one.

## [0.7.0a1] - 2026-12-24

A security release: the framework was attacked as someone would attack a site built with it. Every finding below
was reproduced first, and has a test that fails on the code before. See "Version 0.7.0a1" in the upgrade guide for
what to check in your app.

### Security
- **A forged upload event no longer reaches another person's file.** The handler of a file input takes only a
  file that this page view uploaded.
- **`ModelForm(exclude=...)` holds on the server.** The fields were left out of the form only, so a request could
  still set them (`is_admin`, say). `disabled` elements and forms keep no handler, for the same reason.
- **The nginx recipe no longer lets visitors choose their address.** It passed on the `X-Forwarded-For` they
  sent, which made every limit per address useless. If you copied it, change `$proxy_add_x_forwarded_for` to
  `$remote_addr`.
- **A JSON value cannot be markup in a client component.** One shaped like an element (`{"t": "script"}`,
  `{"raw": "<img onerror=...>"}`), stored in a profile and shown with `Text(self.bio)`, ran as script in the
  browser of whoever looked. It is a `TypeError` now, as on the server.
- **`javascript:` URLs are refused whatever type holds them.** A pydantic `AnyUrl` passed the check, which looked
  at text only.
- **Client-side navigation does not install another site's page.** A link of the site that redirects elsewhere
  could, with `view_transitions=True`, leave the page in place and send its events to the other site.
- **Inserted markup cannot take over the browser runtime.** An element with `id="rw-manifest"` in sanitized HTML was
  read as the runtime's own settings, and an operation in a `data-rw-js-*` attribute could add an `onclick`.
- **Signed and encrypted cookies are sealed for their name**, so the value of one cannot be sent as another's.
  Cookies written by earlier versions read as missing, once.
- **Reset links work once**, and only while the account has the password and the email address they were sent for;
  sign-in links likewise for the address. New: `Accounts.session_stamp(user)`, to end the other sessions when the
  password changes (the sign-in recipe does).
- **Two-factor codes cannot be guessed from many addresses**: `TwoFactor(attempts_per_hour=20)` counts per account.
  The sign-in recipe also limits passwords per account.
- **"Sign in with" recipe:** a provider's identity is attached to an existing account only if both sides verified
  the address, so nobody can open an account in someone's name and wait for them. `OAuth` and `Stripe.checkout`
  have a rate limit per address.
- **`login()` as another user empties the session** of the first user's data and page state.
- **Signing out ends the updates of an open page**, also while they arrive faster than the check for it.
- **CSS values and theme colors with an open quote or bracket are refused.** One in a color that a visitor chose
  switched off every style rule after it.
- `@human` cannot be passed by calling the handler as another event. Deeply nested JSON, `nan`, `inf` and lone
  surrogates in a request are a 400 or 422, not a 500. A request cannot fill the memory with refused rate limits.
- Uploads: a client that stops sending is cut off after 60 seconds; scripts, styles and WebAssembly are served as
  plain bytes; the token of a private file is not written to the log.
- `App(hsts=31_536_000)` sends `Strict-Transport-Security` on requests that came over HTTPS (issue #35). Off by
  default, as it cannot be taken back before it expires. `includeSubDomains` and `preload` go in the header's own
  text: `hsts="max-age=63072000; includeSubDomains; preload"`.
- Web push subscriptions are checked strictly, one user has at most 20 devices, and an email goes to exactly the
  addresses in the list.

### Performance
- Removing many components with `@watch` methods no longer takes time in the square of their number: 4,000 of them
  went from 5.6 seconds to 40 ms.
- The browser no longer moves every row after a deleted one, which also blurred the field being typed in and reset
  inner scrolling. Deleting from a list of 5,000 rows takes less than half the time.
- An update does not walk the component's whole tree twice to find nested components, comparing trees does not
  start over at each wrapper element, and building elements is a little cheaper.
- The sitemap is kept for a minute, the last page of a `Repository.page` needs no count query, and notifications
  to several devices go out together.

### Added
- `@admin.page("review", label=..., summary=...)` (issue #37): your own page in the admin panel, with a tab in the
  menu and a card on the home page. The panel's `auth` always applies to it, together with the class's own.
- `Component.refresh()` (issue #30): a public way to ask for a redraw. Only `State` changes are tracked, so
  a handler that changed data kept outside a `State` — a fresh database read assigned to a plain attribute —
  used to redraw nothing, silently (the reply carried no patches and nothing was logged). Assign the new
  data and call `self.refresh()`, or keep the data in a `State`. In `--dev`, a warning names the handler and
  the attributes when a handler finishes having changed plain attributes and drawn nothing.
- `App.endpoint(path, methods=..., csrf=...)` (issue #29): a public decorator for plain HTTP endpoints, for
  callers that are not the app's browser — the `POST` a mail client sends for RFC 8058 one-click
  unsubscribes (form-encoded body, no cookies, no CSRF token), and webhooks. The handler receives the
  request's `Context` and returns a `Response`; a raising handler is reported to the `on_error` hooks (as
  `kind="endpoint"`) and answered with a 500, `redirect(...)` and the Rational errors become their own
  answers, and the session is persisted before the answer goes out. With `csrf=False` there is no cross-site
  check (authenticating the caller is the handler's job); with `csrf=True` (the default) a request that is not
  a `GET` must pass the same check `@remote` does, minus the JSON-only rule. `@limit`, `@timeout` and
  `Limits(handler_timeout=...)` apply. `rational.stripe` registers its checkout and
  webhook routes this way now.
- `CheckboxGroup(label, options, ...)` (issue #26): any number of a set of options, as native checkboxes in a
  `fieldset` with unique ids, labelled and wired to help and error text like `RadioGroup`. A submit sends the
  ticked values as a list — `[]` when none is ticked, which used to arrive as a missing key — so the handler's
  model takes `list[str]`; `on_change` receives the whole selection as it changes, and `bind=` stores a list.
  `on_change` and `bind=` refuse a value that is not one of the options; a submit is validated by the form's
  model, so use a `Literal` or an `Enum` there. `columns=n`
  lays the options out in `n` equal columns; `direction="horizontal"` puts them on one row. `Checkbox` also
  takes `value=` now, for what its form sends when it is ticked.
- `Stripe.request(method, path, **params)`, `Stripe.subscription(id, expand=[...])` and extra parameters on
  `Stripe.portal(customer, return_url=...)` (issue #27): a public way to read a subscription (`GET
  /v1/subscriptions/{id}?expand[]=default_payment_method` shows the plan, the next payment and the card on
  file), cancel one, call any other endpoint of the REST API with the same parameter encoding and
  `StripeError` as the rest, and send a portal session to a configuration or flow of your choosing.

- `Disclosure(summary, *content)` (issue #16): a native `<details>` the theme styles — a toggle with a
  marker that turns when it opens, the Safari marker hidden — so site navigation and filters panels work
  without JavaScript or an app stylesheet. `open=True` starts it open; `open_from="lg"` keeps it open, with
  no toggle, from that breakpoint up (its widths come from the framework's own breakpoints, so nothing
  copies them by hand).
- `Mailer.send(..., headers={...}, unsubscribe=url)` (issue #18): custom headers on any message, carried by
  all three backends (SMTP, Resend, Postmark). Each header is checked like the rest (one line, a valid
  name) and the ones the mailer writes itself are refused. `unsubscribe=url` writes the two
  `List-Unsubscribe` headers of RFC 8058, which Gmail and Yahoo require of bulk senders.
- `SQLJobStore(database)` (issue #19): jobs and schedules on the app's SQL database, for Postgres-only
  deployments that no longer need Redis. Its tables (`rational_jobs`, `rational_job_keys`) are created on
  first use and left alone by the app's migrations (they start with `rational_`). `claim` is one
  `UPDATE ... RETURNING`, with `FOR UPDATE SKIP LOCKED` on Postgres, so workers never take the same job;
  `release` deletes the claimed record and queues the retry in one transaction. Importable from
  `rational.stores` or `rational.jobs`.
- `App(error_page=ErrorPage)` (issue #21): a `Page` (with an annotated `message` prop, and `status` set to
  the HTTP status) that answers instead of the small fixed error page — a 404 raised in `mount()`, a 403,
  a path parameter that does not validate, a 500 — keeping the site's header, navigation and theme. If
  rendering it fails, the fixed page answers instead.
- `Admin.register(..., actions={"Approve": approve})` (issue #22): buttons beyond edit and delete. Each is
  `async def approve(row) -> str | None` (a message to show, or `None`), appears on the row's page and, on
  the list, runs for every selected row. It runs under the panel's `auth` and is logged as `admin.action`
  with the user and the action's name.
- A `retro` theme preset (`App(theme="retro")`, `rational.styling.theme.RETRO`): the solid job-board and portal
  look of the mid-2010s. A strong blue, white panels with 1px borders on light grey, Helvetica, square-ish
  corners, flat shadows and no animation, with a navy dark mode. Every text color meets WCAG AA (4.5:1) on the
  background it is used on, in both modes, and a test keeps it so. It comes from AcademicRadar, an app built on
  Rational.
- `Paged` is exported from `rational.backend`, next to `Database`, `Model`, `Repository`, `Service` and
  `remote`, so a service method that returns a page annotates it without importing from the module. (#23)
- `TestClient(app, raise_server_exceptions=False)` answers a failing page with its 500 response instead of
  raising, so a test can check what a visitor gets: the status, the headers, the text — after the
  `app.on_error` hooks ran. (#24)
- `Input`, `Select`, `Checkbox`, `Textarea` and `FileInput` take an `id=` that replaces the id derived
  from the field's name; the `-help` and `-error` ids follow it. Two forms sharing a field name (a search
  box in the header and one in the filters, a sign-in form in a dialog and on the page) used to produce
  duplicate ids, which are invalid HTML: clicking the second label focused the first input, and assistive
  technology read the wrong form's help and error text. (#17)
- `Style` has `vertical_align`, `border_collapse`, `overflow_wrap`, `word_break`, `filter`, and a
  `line_clamp=n` shorthand that writes the `-webkit-box` declarations (an explicit `display`/`overflow`
  on the same style wins). Those needed `raw=` before, which skips the property checks and resolves no
  theme tokens. (#15)

- `Database.migration_engine()`, which generated `env.py` files use: migrations connect with the database's own
  options (TLS, credentials).
- A job store may have `renew(record, until)`; the ones in the framework do. See Fixed.

### Changed
- What a visitor typed, ticked, chose or opened stays when something else in the component changes: a message pushed
  to the page used to empty a half-filled form, depending on what else had changed. A field takes the server's
  value when that value is a new one, or when the update answers its own event or its form's submit.
- A form sent again with the same values before the first answer arrives (a double click on "Pay") is sent once.
- `ModelForm` gives `None` for an optional number, date or choice left blank, not a validation error.
- A secret key too short to sign with (under 32 bytes), current or old, stops the app when it is created and names
  the setting (issue #39). The app used to start, report ready, and fail at the first page that signed something.
- `submit()` of the test client sends the checkboxes that the page shows ticked, as a browser does.

### Fixed
- A box of a `ModelForm` whose field defaults to `True` can be unticked. Browsers send nothing for an unticked box,
  so the model's default came back, and a visitor who opted out was recorded as opted in.
- The admin's form to add a row starts a boolean as its column's default says, in Python or in the database (issue
  #38). `default=True` was saved as `False`. Saving a row no longer turns a boolean that is `NULL` into `False`.
- An open `Modal` no longer blocks the page when its component is drawn again: it became invisible and stayed modal.
- Live updates come back after the stream was refused (a 502 during a deploy, a rate limit). The browser tries again,
  later each time. It gave up for good before.
- A click that is on its way while the page is drawn again reaches the row it was meant for, or nothing, when the
  rows have a `key=`. It could reach the row that had taken its place, and delete that one.
- A job that runs longer than its lease keeps it, so another worker does not run it a second time.
- `redirect(...)` in a render that was pushed takes the visitor there. A cancelled `@cached` call does not leave the
  others waiting. `@watch` hears of changes made in background tasks. A page someone is watching does not expire.
- Tables of the SQL stores are created safely by several workers at once. A Stripe checkout no longer waits for
  itself when the session is in use.
- The admin panel writes only the fields that were changed, so two people editing one row do not undo each other's
  work, and says which rows it could not delete.
- Client components: `f"{x:.2f}"` and `round()` round a tie to the even digit, as Python does; `list.index(x, start)`
  and `str.count(x, start)` use their bounds; a bare `raise` after a `try` is no longer mistaken for one inside
  `except`; a component that leaves the page is released at once.
- `rational.call(..., {verb: "GET"})` leaves out `null` and repeats the name of a list, and `list[int]` works as a
  parameter of `@remote(method="GET")`.
- A `<textarea>` or `<pre>` keeps a first line break. A chosen file stays when its input's label changes. An anchor
  such as `#100%` does not break client-side navigation, which now also updates the page's `lang` and `dir`.
- The heading ids of a Markdown page are unique, and a file that starts with a byte order mark is read.
- `js.*` operations in a client component take values that are only known in the browser (issue #33).
  `on_click=js.set_locale(tag)` in a loop over the languages, or `self.run_js(js.set_text(name, "#label"))`
  in a method, used to fail to compile ("js.set_locale() cannot be called in client code", "run_js() takes
  constant js.* operations"): only operations written with constants worked. The operation is now built when
  the component renders, with that render's values, and run on the event. `js.confirm`, `js.optimistic`,
  `js.set_attr`, `js.toggle_attr` and `js.set_theme` still need constant arguments there, since Python checks
  or arranges them when the page is built, and say so. Such an operation acts on its own element unless it names
  a target, and may stand in a list with others and a handler.
- The `soft` preset in light mode (issue #31): `primary` is `#0f766e` now and `primary_hover` `#115e59`, so white `on_primary` text on a primary button is 5.47:1 (WCAG AA) instead of 3.74:1, and `primary` used as a link color on `surface` reads too. A test checks every pair of theme colors that meet as text and background (button labels, links, muted text, the status colors) in every preset and mode, so this cannot come back.
- An `async def` given as the `paths=` of a parameter route works now: the sitemap and the static export
  await it before listing the page's URLs. It used to fail with `TypeError: 'coroutine' object is not
  iterable`, which kept database-backed pages — the ones a site most wants listed — out of the sitemap
  and made apps keep a synchronous cache of slugs for a background task to refresh. (#20)
- `rational db revision --autogenerate` no longer writes a migration that drops the `rational_sessions`
  table `SQLSessionDriver` creates in the app's own database. The generated `env.py` leaves tables named
  `rational_*` that are not in the app's metadata out of the comparison, so an `alembic check` step in CI
  passes too. Running such a migration would have signed everyone out. (#25)


## [0.6.2a1] - 2026-12-07

### Added
- Diagrams drawn from the code (`rational.diagrams`): an ERD of the database tables, with their keys and the
  foreign keys between them, and a UML class diagram of the pages (with their routes), the components they use
  and the services (with their endpoints), with props, state and methods. Each comes as Mermaid text or as an
  SVG drawn in pure Python (no Graphviz, Node or network), light or dark with the viewer's system.
- `python app.py --diagrams DIR` writes `erd.mmd`, `erd.svg`, `uml.mmd` and `uml.svg`; `--diagram-kinds`,
  `--diagram-only` and `--diagram-skip` choose what to draw.
- The admin panel has a Diagrams page (`/admin/diagrams`) that shows either diagram in the page's theme, with
  a checkbox per table, per kind of class and a field for name patterns, and Export SVG and Export Mermaid
  buttons that download what it shows. `Admin(..., diagrams=False)` leaves it out.
- `self.t()` in client components. It translates in the browser as on the server: the same catalogs,
  fallbacks, plural forms (by the browser's `Intl.PluralRules`), ordinals and `{n:number}` / `{n:percent}`.
  A page with such a component carries the catalogs of the visitor's language in its manifest;
  `I18n(..., browser="all")` sends every catalog, and the browser then picks the language as the server would
  (the `rw_lang` cookie, then its own languages), so a static export's client components speak them all.
- `SortableList` in client components: written in a client component's `render()`, it runs in the browser,
  where the mouse, the keyboard and the Move buttons reorder the rows with no request.

### Fixed
- In a client component, an event lambda that captures a value with a default (`lambda i=i: self.pick(i)`)
  keeps it, as on the server: only a parameter without a default receives the event's value. In the browser
  the event's value (or `null` for a click) replaced the captured one, and a default naming the parameter's
  own name (`i=i`) failed when used. Defaults are now evaluated once, where the lambda is made, as in Python,
  also for a lambda made in a `for` statement, whose variables belong to the whole method.
- A page whose only handlers are browser operations (`js.set_locale(...)`, `js.toggle_theme()`, ...) or menus
  keeps no view on the server and starts no session, and `--export` writes it. Such a page was treated as one
  with server events: the export skipped it, and every visit kept a view in memory that nothing would use.
- A test of what page snapshots leave out no longer fails when the random session id happens to contain
  "4111".

### Changed
- `self.t()` and `ctx.t()` give a framework key that no catalog has (`rw.sortable.move_up`) its English text,
  as the framework's own components show it, instead of the key; an app key no catalog has is still the key.
- The admin panel has a new look. A bar at the top holds the panel's name and a tab per model, the current
  one highlighted (and marked `aria-current="page"`). The index shows a card per model with its row count and
  an "Add a row" button. A list page has its heading, row count and "Add a row" button on one line, the search
  field above the table, and "Delete the selected rows" only once rows are selected. Forms sit in a card of a
  readable width, with "Back to the list" and "Delete" below them, apart.

## [0.6.1a1] - 2026-12-07

### Fixed
- Event handlers made by one factory each validate their payload with their own type. Handlers that share
  a code object also shared the first one's payload type, so in an admin panel with several models only the
  first model to be saved could be saved: the others were checked against its form, or failed with a 500.
- The admin panel keeps its pages off the window's edges: its content is centred, up to 1280 pixels wide,
  with padding on every side. The links, headings and tables touched the left edge of the browser.

## [0.6.0a1] - 2026-12-06

### Security
- Constraints written with `Annotated` are enforced: `limit: Annotated[int, Field(ge=1, le=100)]` on a
  `@remote` parameter, a page path parameter, an event handler's payload or `Socket.receive`'s message.
  The framework read these annotations without their metadata, so `?limit=100000`, an empty name or
  `/items/0` reached the code as if valid.
- A page path parameter keeps its type when another annotation of the page exists only for type checkers
  (imported under `if TYPE_CHECKING:`). It arrived as an unvalidated `str`: `/items/abc` rendered the page
  for `item_id: int`. A path parameter whose own type cannot be resolved is now an error when the page is
  registered.
- `@limit` on a `@remote` method also counts the calls a client component makes while the server renders it
  (`await self.remote(...)` in `mount()`), in the same budget as the HTTP endpoint. Reloading the page ran a
  rate-limited method without any limit.
- Requests refused by the new-visitor limit (`Limits.new_visitor_pages`) no longer create a session. Past
  the limit, one address could still push out the sessions of first-time visitors who had not clicked yet,
  and with a persistent session store each refused request wrote a record that was kept for an hour.
- A page view whose update stream opens over a WebSocket leaves the first-time visitors' pool, as it does
  over SSE. Until its first event, a flood of anonymous requests could push it out.
- An event handler validates its payload when another of its annotations exists only for type checkers (a
  return type imported under `if TYPE_CHECKING:`, say). The handler got the raw, unvalidated input, and only
  a warning reached the log. A handler whose payload type itself cannot be resolved is now an error when the
  page renders it, like a path parameter's; so is a `Socket.receive` message type, and a `@remote` method's
  parameter or return type, when the class is registered (with a message that names it).
- A sign-in link works once across all the app's workers, as documented. `Accounts` kept used links in
  each process's memory unless given `store=`, so on four workers one link signed in four times. It now
  uses the app's persistent session store by default.
- One IP address holds at most `Limits.pages_per_ip` page views (500); past that, the one it used least
  recently goes. Only visitors without a cookie were limited, and a session is cheap to open: six addresses
  filled the pool of 5,000 page views in eight seconds, and the next click of everyone else was answered
  with 410. An office behind one address shares the quota (raise it for an intranet), and `None` turns it
  off. A warning is logged when an address reaches it, since that address may be a reverse proxy the server
  was not told about.
- Limits per address count an IPv6 `/64` network as one address: the page-view quota, `new_visitor_pages`
  and `@limit(per="ip")`. One customer has `2**64` addresses there, so counted one by one they limited
  nothing.
- Page snapshots (`App(page_snapshots=...)`) no longer pile up in the store. One was written for every
  interactive page load and kept for a day, none was ever deleted, and they outlived sign-out with
  everything typed on the page in them. Now:
  - a page nobody has used yet keeps its snapshot for one hour; its first event or open stream extends that
    to the full time (a stream did not for first-time visitors, so a page that only receives pushes could
    not resume after an hour);
  - a page view dropped because its session or address is over its quota loses its snapshot too;
  - signing in or out deletes the snapshots of the session's page views, which nothing could resume anyway.
- A page view no longer grows in memory while it is open:
  - it kept the request of its last event, body included (up to `Limits.max_request_bytes`, 64 KiB), until
    the next one. The request is let go when its response is built;
  - a style built from a changing value (`Style(width=f"{n}px")`) added a class on every change, on the
    server and in the browser, and none was ever dropped: 5,000 clicks left 5,002 classes. Past 2,000
    classes (or twice what the page really uses) the browser is told to drop its rules (`css_reset` in the
    reply) and gets the page again with the rules it uses now.
- Roles are checked on every request that acts for a visitor: page loads, events, push streams (also while
  they are open, at each keepalive), `@remote` calls (client components' included), socket messages, and page
  views rebuilt from a snapshot. A role removed while a page is open takes effect at once. A signed-in visitor
  without the role gets 403 ("Not allowed"), never a hint of what the page holds.
- `auth=` refuses text other than `"required"` where it is declared. `auth="admin"` used to protect nothing.
- A radio group, combobox or date picker refuses on the server a value it did not offer, or a date outside its
  `min`/`max`, before your handler runs. A data grid ignores a sort that is not a declared sortable column and
  bounds the page size; `grid_view()` does the same for a sort or page taken from the URL.

### Added
- An admin panel generated from SQLAlchemy models (`rational.admin`). `Admin(app, auth=role("admin"))`
  and `admin.register(Note)` give a list of each model's rows (sortable, paged, searchable, with selected
  rows deleted together), a form to add a row and a page to edit or delete one, under `/admin`. `auth` is
  required and checked on every page and event; deleting asks first; each change is logged with the user
  who made it. Columns named like passwords, secrets, tokens or hashes stay out unless named.
- Hot reload keeps the page's state in `--dev`. After a code change restarts the app, the browser reloads
  the page with the new code and the state it had: you stay signed in, each component's state is put back
  (a value the code no longer fits starts from its default), and client components keep their browser
  state. While the supervisor runs, sessions, page snapshots and the made-up secret key live in a SQLite
  file in the temporary folder, deleted when it stops; a store or key the app configures is used instead.
- Devtools in `--dev`: a **Rational** button on every page with events opens a panel with the page's
  component tree as the server holds it (each component's class and file, props, state, handlers, and a
  client component's state in the browser; hover to outline it) and the newest 100 updates (the event and
  the method it ran, its payload, round-trip time, and each patch; pushed updates too). It reads
  `/_rational/dev/inspect`, which exists in debug mode only.
- Client components reach the browser. `canvas = Ref()` with `h("canvas", ref=self.canvas)` gives the
  element as `self.canvas.current` (`None` on the server); `browser` is the page's global scope
  (`browser.localStorage`, `browser.navigator.clipboard`...), and `new(browser.Date)` builds a JavaScript
  object. `npm("canvas-confetti@1.9.3")` (exact versions only, from esm.sh or `cdn=`) and
  `js_module("/static/x.js")` declare modules that `await mod.load()` imports in the browser; the CDN's
  origin is added to the page's Content-Security-Policy. Code on these JavaScript values is compiled as
  written, keywords becoming an options object; a parameter annotated `JSValue` takes one from a callback.
  An element with a ref keeps what code adds to it when the component re-renders: its added attributes,
  and its children when `render()` gives it none. On the server, `browser`, `load()` and `new()` raise
  `BrowserOnlyError`.
- Notifications: `Notifier(app).send(user_id, title, body, url=..., email=...)` keeps a notification for the
  in-app list (`recent`, `unread`, `mark_read`; in memory or `SQLNotificationStore`), updates the user's open
  pages at once, on every worker with a bus (`NotificationBell` shows the live unread count), emails it, and
  pushes it to each of the user's devices with web push (`rational.webpush`: RFC 8291 encryption, VAPID
  signatures, only to known push services; expired subscriptions are forgotten). `subscribe_button` asks for
  permission and subscribes a device; the `Pwa` service worker shows the notifications and opens their link.
  Passkey and push errors are framework messages now (`rw.passkey.*`, `rw.push.*`), shown to visitors in
  their language.
- Passkeys: `Passkeys(app, origin=...)` renders buttons that make a passkey and sign in with one (WebAuthn),
  and checks the answers: a signed challenge that works once, the site's origin and RP ID, the user's
  verification, and the signature (ES256, Ed25519, RS256) and counter. The browser's dialog opens within the
  click, as Safari requires; its answer reaches the button's new `on_passkey` event. Tested with a software
  authenticator and with Chromium's virtual one.
- Two-factor sign-in: `TwoFactor(app)` checks codes from authenticator apps (TOTP, RFC 6238) and runs the
  second step of signing in (`begin` after the password, `complete` with the code, which then signs the user
  in), with recovery codes. A code works once, on every worker; after 5 wrong codes or 5 minutes the password
  is needed again. `qr_code()` draws the setup QR code with the new `twofactor` extra (segno).
- Installable apps: `Pwa(app, name=..., icons=[...])` serves a web app manifest and a service worker, links
  them from every page with the theme colour (following light and dark mode), and shows a translated
  offline page when the network cannot be reached. The worker keeps only the offline page, its stylesheet and
  the files listed in `precache`: pages, events and API calls always go to the server. It works under a root
  path, with `csp=True` and in a static export.
- Content collections: `Collection("content/blog", schema=Post)` reads a folder of Markdown files with YAML
  front matter into typed entries (slug from the path, front matter checked by a Pydantic model, drafts left
  out, heading anchors for a table of contents) to render in pages, and `paths()` exports them statically.
  HTML in the files is shown as text unless `allow_html=True`. The `content` extra installs markdown-it-py
  and PyYAML.
- `ErrorBoundary`: a part of the page whose components fail to render shows a fallback (or a translated
  message, with the exception in debug mode) while the rest of the page renders and keeps working, on the
  first render and on later ones. `fallback(error, retry)` can offer a "Try again"; `on_error` reports the
  error. `Redirect`, `NotFound`, `Forbidden` and `Unauthorized` pass through.
- Numbers, percentages, dates and times in the visitor's language: `ctx.format_number`, `format_percent`,
  `format_date`, `format_time` and `format_datetime`, the same functions in `rational.formatting`, and
  `{n:number}`, `{n:percent}` and `{d:short}` to `{d:full}` in catalog messages. The data (separators,
  grouping, native digits, month and day names, the four date and time styles, flexible day periods) comes
  from Unicode CLDR 47 for its 413 modern locales, generated into the package (about 28 KB compressed); no
  new dependency.
- Ordinals: `t("place", ordinal=22)` picks `place.two` ("22nd") by the language's CLDR ordinal rules, for
  the 104 languages CLDR 47 lists; `ordinal_category(locale, n)` gives the category.
- `State(..., snapshot=False)` keeps a value out of page snapshots (a card number, a one-time code). It
  starts again from its default when another worker takes the page over, so prefer reading such values from
  the submitted form.
- `TestClient(app, address="203.0.113.9")` sends its requests from that IP address, to test what is limited
  per address. `Context.client_address` is the address a request came from.
- Health checks: every app answers `/_rational/live` (the process is up) and `/_rational/ready` (it can
  serve: the database, the session store, the bus, the page snapshot store and the rate limiter's store,
  plus checks you register with `@app.health.check`). Readiness answers 503 when a check fails and while the
  server stops. Its body only names each check as `ok` or `failed`; the reason goes to the log. Each check has
  a timeout, the answer is kept for a second, and the routes create no session.
- Prometheus metrics, with no extra dependency: `Metrics(app, token=...)` serves `/metrics`. It counts HTTP
  requests and their duration by route template, events by outcome, page views held, open push streams, jobs
  and rate-limit refusals, and `metrics.counter()`, `gauge()` and `histogram()` add your own. It is off until
  you create it; protect it with the token, which is compared in constant time. Nothing a visitor sends becomes
  a label, and each metric stops adding series at `max_series`.
- `@cached(ttl=...)` keeps the result of an async function or service method, in memory (bounded, least
  recently used first) or in any key-value store such as Redis, shared by every worker. Results are stored as
  JSON and read back strictly through the return annotation, never pickled; a stored value that does not fit
  is ignored. Callers asking for the same missing key wait for one computation, exceptions are not cached, and
  a store that is down only costs speed. A method must say what its result depends on (`vary=`, `key=` or
  `shared=True`), so one person's result is not served to another. `invalidate()` and `invalidate_all()` are
  in `rational.cache`.
- The `http.request.completed` log record has a `route` field, the route template. `app.logging.observers`
  is called with every structured record, and the Redis bus, session driver and job store have `ping()`.
- `PostgresBus`: a bus over PostgreSQL `LISTEN`/`NOTIFY`, so several workers need only the database
  (`pip install "rational[postgres]"`). It takes a DSN or an `asyncpg` pool. A message of any size up to
  16 MiB arrives whole (one notification holds less than 8,000 bytes, so larger ones travel in pieces), and
  after losing its connection the bus reconnects with a growing delay and listens again. Messages sent while it
  is away are missed, as with `RedisBus`. No SQL is built from a channel name or a message, and a name longer
  than PostgreSQL keeps (63 bytes) is hashed, so two long room names never share a channel.
- CI runs three worker processes of one app against real Redis and PostgreSQL, once with each bus, and checks
  that a push, a session, a rate limit and a job work across them. It also builds the Docker recipe from the docs
  on a project made by `rational new`, starts it, and checks that it answers and stops on `SIGTERM`.
- Roles and permissions: `auth=role("admin")` or `auth=permission("users.delete")` on pages, sockets and
  `@remote` methods, and `@requires(...)` on event handlers and other async methods (holding any one of the
  names is enough; a tuple needs all). `@app.roles` says where a user's roles come from and may map roles to
  permissions. `await ctx.require_role(...)`, `has_role()`, `require_permission()` and `has_permission()`
  check inside your code. Unlike `auth="required"`, a role on a method also applies when your own code calls
  it in process. See the new "Roles and permissions" page.
- Translatable framework messages: every sentence the framework shows a visitor (the validation summary,
  the expired page, 404 and other error pages, rate limits, bot checks and CAPTCHA, sign-in and checkout
  errors, socket errors, component labels) has a key starting with `rw.`. Define the key in an `I18n` catalog
  to translate it; English is built in, and an app without `I18n` is unchanged. Pydantic field errors are
  translated by error type (`rw.pydantic.<type>`), with the constraint values as parameters. The i18n page
  lists every key. `Context.localize()`, `I18n.lookup()`, and `rw:offline` events now carry a `message`.
- Plurals follow each language's rules from CLDR 47 (`zero`, `one`, `two`, `few`, `many`, `other`), for 219
  languages, with no extra dependency: `rational.plurals.plural_category(locale, count)`.
- More events: `on_pointerdown`, `on_pointerup`, `on_pointermove`, `on_pointercancel`, `on_pointerenter`,
  `on_pointerleave`, `on_hover`, `on_focus`, `on_keyup`, `on_scroll`, `on_touchstart`, `on_touchmove`,
  `on_touchend`, `on_touchcancel`, `on_dragstart`, `on_dragover`, `on_drop` and `on_dragend`. A handler
  receives a typed payload by annotation (`Pointer`, `KeyPress`, `Scroll`, `Touch`, `Drag`), every field
  typed and bounded; `on_click`, `on_keydown` and `on_enter` can ask for one too. The browser sends the
  frequent ones (pointer moves, scrolling) at most every 0.1 s; `@throttle(seconds)` changes that.
  `drag="id"` makes an element draggable, with the mouse and with the keyboard (Space to pick up, arrows to
  choose a drop target, Space to drop, Escape to cancel), announced to screen readers in the visitor's
  language (the `rw.browser.drag_*` keys). `Drag.dropped` says whether it landed on one of the page's drop
  targets. The theme marks a drag for the eye: a grabbing cursor, the dragged element dimmed, and a dashed
  outline on the drop target it is over or that the keys chose (`[data-rw-drag]`, `[data-rw-dragging]`,
  `[data-rw-drop-over]`). It works the same in Chromium, Firefox and WebKit. Client components get the new
  events too, with their payload as a dictionary.
- `RadioGroup`, `DatePicker` (the browser's date input, with typed `min`/`max`) and `Combobox` (a static list
  filtered in the browser, or options loaded as the visitor types with `on_search`), each labelled and
  following its WAI-ARIA pattern, with `bind=`, `help=` and `error=` like `Input`. Their refusals (an option
  that is not listed, a text that is too long) are messages of the catalog (`rw.choice.not_listed`,
  `rw.text.too_long`), in the visitor's language.
- `VirtualList`: thousands of rows of a fixed height in a scrolling box, with only the rows in view (and a
  screenful more on each side) in the page. The rows come from a sequence or from `load(start, stop)`, plain or
  `async`; scrolling, by mouse, touch or keyboard, brings in the rest. It works under a strict
  Content-Security-Policy, and screen readers hear each row's position in the whole list.
- `SortableList`: a list the visitor puts in order by dropping a row on another, with the keyboard (Space,
  the arrow keys, Space), or with each row's Move up and Move down buttons. `on_reorder(keys)` hears the new
  order; a drop of a key that is not in the list changes nothing. Its words are in the message catalog.
- `DataGrid`, with `GridColumn`, `GridView` and `grid_view()`: a table of one server-loaded page with sortable
  columns (`aria-sort`), paging, row selection and a loading state; `GridView.order_by()` feeds
  `Repository.page()`. A control outside a `<form>` shows server-side field errors in its own wrapper. The
  words the grid writes itself (the summary of the rows shown, Previous and Next, the selection labels,
  "Loading…" and "Nothing to show") are messages of the catalog (`rw.grid.*`), in the visitor's language.
- File uploads: `FileInput(label, on_upload=..., accept=..., max_size=..., multiple=...)` uploads each file as
  soon as it is chosen, and the handler receives an `UploadedFile` (name, checked type, size, storage key and a
  download link). Each file gets a line under the input with a progress bar, which ends with a check mark or
  with the reason it was refused, and `rw:upload` events report the same steps. Files go through the page's
  event queue, one at a time, so a click during an upload waits for it. The browser refuses a file that is too
  large or of a type the input does not take before sending it, in the visitor's language. The server checks
  again: the CSRF token, the page view's own file input, the rate limits before the body is read, the size as
  the body arrives, and the declared type against the file's first bytes (HTML and SVG are refused unless the
  input names them). A refused file, or one whose handler raises, is deleted again.
- Storage for uploads: `App(storage=LocalStorage("folder"))` serves files at `/_rational/files/` through signed
  links that expire, with `nosniff`, and as downloads except for a short list of image, audio, video and text
  types. `S3Storage` stores them in AWS S3, MinIO, Cloudflare R2 or Backblaze B2, with Signature Version 4 over
  `httpx` and no AWS SDK (`pip install "rational[s3]"`); large files go up in parts. `Limits` gains
  `max_upload_bytes` (10 MiB), `upload_rate` (30 files a minute per IP address) and `upload_quota` (500 MiB an
  hour per IP address). `PageView.upload()` sends a file in tests. CI runs the S3 tests against MinIO.
- An extension in `accept` means the same type on every server and Python version (`mimetypes` reads the
  Windows registry, where Excel claims `.csv`), and a CSV that a Windows browser calls an Excel file is taken
  as a CSV when its bytes are text.
- Docs: a "File uploads" page.
- Docs: one path through the docs (quickstart, tutorial, guide, reference) on the front page; a page with every
  `App` argument and its default; a page with every command, flag and environment variable; an "Upgrading"
  page with what each release asks of you; migrations in the tutorial; `computed`, `watch`, `Suspense` and the
  migration functions in the API reference.
- Docs: an "Events" page: every event and its payload, streams and `@throttle`, hover and touch, drag and drop
  with the keyboard, and testing them; with a task board you can run.
- Docs: a "How it works" page with a diagram and a glossary; a troubleshooting page for HTTP 410, 409, 403 and
  429 and `ClientCompileError`; how-to guides for sign-in from start to end, routing, running behind nginx and
  Docker Compose (server-sent events and WebSockets included), and running several workers, with their code
  tested. The batteries page is split into one page per topic.

### Changed
- For custom backends: a session backend needs `discard(session)` and an `on_saved` attribute (`None`, or a
  coroutine function the store calls after each write), and a bus needs `async close()`. The built-in ones
  have them.
- `App.websocket_context()` is gone: `app.context_for()` takes a WebSocket as well as a request.
- A client component's `await self.remote(...)` while the server renders it runs the method the way the
  HTTP endpoint does: `auth="required"` answers "Authentication required" to a signed-out visitor, and
  `Limits.handler_timeout` and `sync_handlers="thread"` apply.
- `app.background.spawn(coro)` runs a task the app waits for (up to a few seconds) when it stops;
  `app.bus_origin` names this worker on the bus.
- The protocol constants (`PROTOCOL_VERSION`, the `/_rational/...` paths, the WebSocket close codes) live in
  `rational.wire`. A page's push stream lives in `runtime.push`: `subscribe()`, `unsubscribe()`,
  `publish()` and `schedule()` (was `PageRuntime.schedule_push()`).
- Internals, for contributors: the framework's routes are in `rational.endpoints`, live sessions across
  workers in `rational.livesession`, client modules in `rational.client.registry`, and annotation
  resolution in `rational.typehints`. Events and push streams share one admission check, remote calls one
  pipeline (`call_remote`), and the event and socket message limits one `TokenBucket` (`rational.limits`).
  Small helpers replace copies: `maybe_await()`, `ops_json()`, `json_plain()` (now in `rational.state`) and
  `Context.require_app()`. The marks decorators leave on functions (`@remote`, `@limit`, `@human`, `@timeout`,
  `@threaded`) have private names listed in `rational.markers` instead of invented dunder names such as
  `__rw_remote__`.
- `Accounts(store=...)` takes a key-value store (`RedisSessionDriver(url=...)`, say), not a job store;
  passing `jobs.store` is an error that says so. Leave it out to use the app's persistent session store.
- `SessionDriver` is now called `KeyValueStore` (the old name still works) and has a sixth method,
  `close()`. The app closes its session store, page snapshot store and rate limiter's store when it stops,
  and `Jobs(app)` closes its job store; each closes only a connection it opened from a URL. A custom
  `SessionBackend` or job store needs `close()` too. `claim_once(store, key, ttl)` gives a key to the first
  caller across every worker.
- `RedisBus()` without a client or URL raises `ValueError` (it raised `TypeError`), like the Redis session
  driver and job store. All three name the `rational[redis]` extra when `redis` is missing.
- OAuth: a provider learns who signed in through `Provider.identify(tokens, nonce=..., form_user=...)`,
  which asks the userinfo endpoint by default and reads the ID token for Apple. Override it for a provider
  that names the person in its token answer; the sign-in flow no longer checks for `Apple` by type.
  `Apple.user()` raises `NotImplementedError` (Apple has no userinfo endpoint).
- `rational.security.b64url_encode()` and `b64url_decode()` are public.
- `Accounts` is an abstract class: a subclass without `find()` and `get()` fails when it is created, not at
  the first email. `save_password()` and `mark_verified()` stay optional; they are needed only for password
  resets and email verification, and their errors now say so.
- Pages with any `auth=` are left out of static exports and sitemaps, not only `auth="required"` ones, and
  the open push streams of such a page end when the visitor signs out or loses the role.
- `PageRuntime.requires_user` is now `PageRuntime.auth`, the value the page declared.
- Every public class, method and function of the package has a docstring, and ruff checks it (D101 to
  D103).
- `PageRuntime` hands three jobs to classes of their own: `ComponentTree` (what is mounted where),
  `PageScripts` (the scripts the browser loads) and `PageTasks` (background tasks). Its attributes and methods
  keep their names.
- An exact `.zero`, `.one` or `.two` catalog entry still wins for those counts, but only for a count shown
  without decimals: `1.0` follows its language's rules.
- `ModelForm` renders a required `Literal` or `Enum` of up to four strings as radio buttons and a `date`
  field as a date picker with `min`/`max` from its constraints; `json_schema_extra={"widget": "select"}`
  keeps the select. `ModelForm(submit_label=)` defaults to `None`, the translatable "Submit".
- `Context.locale` reads the WebSocket handshake's cookie and `Accept-Language` header, so sockets get the
  visitor's language.
- `on_hover` is an event (it was refused as unknown).

### Fixed
- A date or time field shows its focus ring in WebKit (Safari, Epiphany). WebKit does not count these as
  text fields, so their keyboard focus never matched `:focus-visible` and showed no outline.
- `pip install "rational[docs]"` installs Alembic, so the API reference of `rational.backend.migrations`
  builds (Read the Docs failed on it).
- A schedule (`@jobs.every`) no longer runs a moment before its interval starts. On Windows a timer can
  wake up to 16 ms early, so a job due at the start of an interval could run at the end of the one before.
- With `bootstrap()` and a dark theme (or system mode on a dark screen), Bootstrap's white page was
  drawn under the theme's light text, leaving most text unreadable. The adapter now points Bootstrap's page
  colours at the theme's.
- The `DataGrid` sort arrow was below WCAG AA contrast on the header in the light `modern` and `soft`
  themes; it now takes the header's colour.
- `touch()` on the in-memory stores (`MemorySessionDriver`, `LRUMemoryStore`) no longer brings back an
  entry that has expired but was not swept yet, so a session that timed out stays signed out, as with the
  SQL and Redis drivers.
- Keyed rows that change order are moved in the browser, not replaced: the fine-grained patch sent one
  replacement per position, so a reordered row lost its state, and the button the visitor was on lost the
  focus. The focus also comes back to an element the update moved.
- Personal pages and API answers stay out of shared caches. A page with no `cache_control` of its own, sent to
  someone with a cookie or an `Authorization` header, is `private, no-cache`; it was `no-cache`, so with an
  `ETag` a shared cache could give one person's page to the next. A page with `auth=` is `private` whatever
  it declares. `@remote` answers are `no-store` (they had no `Cache-Control`), and a `GET` that may be cached
  says so with the new `@remote(cache_control=...)`.
- Account links (`?token=`) and OAuth's one-time `code` no longer appear in the server's access log: the app
  blanks those query values in uvicorn's log lines once it starts, however it is served.
- `/api/docs` loads Swagger UI from the CDN with integrity hashes, so the browser refuses changed files; the
  page holds the visitor's CSRF token.
- A client component loop that awaits `self.remote(...)` with no `sleep` stops once the component leaves the
  page. It went on calling the server for as long as the tab was open.
- `app.run(log_level=...)` and `app.run(root_path=...)` raised a `TypeError` (uvicorn got the value twice), and
  so did a uvicorn keyword the framework sets itself, such as `proxy_headers` in `--prod`. Now a keyword named
  like a flag beats the flag (`workers` too), and other keywords beat the framework's choice.
- Under hot reload, the uvicorn keywords of `app.run()` were dropped: the restarted app was started from the
  flags only. It now gets them; a value that cannot be passed to another process turns hot reload off, and
  the banner says which keyword.
- `python -m rational --help` exited with an error and printed only the usage lines. It lists the flags now.
- With `--no-reload`, the banner said to "run the app file as a script" to get hot reload. It says
  `hot reload off (--no-reload)`.
- `RedisBus.subscribe()` waits until Redis confirms the subscription (up to `subscribe_timeout`, five
  seconds). It returned as soon as the command was sent, so a message published right after it, on another
  connection, could reach Redis first and be dropped: a session change missed by another worker, say.
- `RedisBus` no longer loses a subscription made while its reader was ending after the last unsubscribe.
- A `RedisBus.subscribe()` that fails or is cancelled no longer leaves its callback registered.
- `MemoryBus` forgets a channel once its last subscriber leaves. Socket rooms use one channel each, so the
  empty ones piled up.
- A page that cannot be resumed (a deploy changed the state it saved) no longer leaves running what its
  `mount()` started: each event sent to it added another task.
- Client components:
  - `except Exception` and a bare `except` no longer catch the stop of a component that has left the page.
    A loop such as `while True:` with `await asyncio.sleep(5)` inside a `try` ran for as long as the
    browser tab stayed open.
  - A client component that takes the place of one of another kind (`Editor() if editing else Preview()`)
    now appears. The old one stayed, with the new one's props.
  - A client component that replaces another no longer stops responding when the old one's unfinished
    work (a `sleep` in its `mount()`, say) ends after the swap.
- Building from source needs hatchling 1.27, the first version that reads `license-files` as a list; the
  declared minimum, 1.24, failed with "Field `project.license-files` must be a table".
- Docs:
  - The deployment recipes say that `--prod` trusts `X-Forwarded-*` only from `FORWARDED_ALLOW_IPS`
    (127.0.0.1 by default). Behind a proxy on another host, every visitor otherwise seems to come from the
    proxy and shares one rate limit, and cookies lose `Secure`.
  - The beginner crash course's first app now adds the note you type (its input did nothing, and it passed
    `max_width` to `Column`, which has no such option).
  - Tutorial step 3 shows server-side validation with a name that is too long, since the browser stops an
    empty form first.
  - Corrected: `raise redirect(url)` (`Redirect` is not exported), the session hash on the bus channel, what
    static export skips, which `js` operations take a target, `session.user`, the runtime's size, the
    `mobile` breakpoint, browser-side debouncing, the exact-count plural rule, static pages with client-side
    navigation, `uvicorn-worker` instead of the deprecated `uvicorn.workers`, and the settings and file
    trees of the blog, user-platform, social-network and media examples.
  - README links work on PyPI.

## [0.5.1a1] - 2026-11-24

The fixes from the code review of 24 November 2026.

### Security
- A flood of anonymous requests no longer pushes out the visitors who use the site (a burst of 5,000
  cookie-less requests expired every live page; 100,000 signed everyone out). A first-time visitor's
  page views and session wait in a separate, smaller pool until the browser comes back with the session
  cookie; one session holds at most 16 page views (its own oldest goes first); one IP address opens at
  most 60 interactive page views a minute without a cookie (429 past that); and with a persistent
  session store or page snapshots, a first-time visitor's records are kept for an hour, not a day.
- The event rate limit counts per browser session, not per page view, so opening new page views no
  longer refills it.
- `@remote` calls other than `GET` from a request that carries cookies but has no framework session
  (an app that signs people in with its own cookie) must carry the `X-RW-CSRF` header, which another
  site cannot add without a preflight; `rational.call` and the Swagger page always send it. Bodies must
  be JSON (415 otherwise), whatever the FastAPI version. On FastAPI 0.110, another site could call an
  `auth="required"` method with the visitor's cookie.
- Stripe checkout links: `stripe.checkout_url(self.context, ...)` binds a link to the visitor's session,
  and a link that names a `customer` must be bound. Links expire after an hour (`link_ttl`, was 24
  hours), and prefetches and `<img>` requests are refused, so only a click creates a Checkout Session.
  Site paths need `Stripe(base_url=...)` outside `--dev`: the request's `Host` header no longer decides
  where Stripe sends the customer back.
- Persistent session stores key records by a SHA-256 of the session id, and page snapshots hold that
  hash, so a copy of the store holds no usable session tokens. Existing records are not found after
  upgrading: everyone signs in again, and open pages reload.
- `SMTP(security="none")` refuses a `username` unless the server is on this machine: the password
  would cross the network in clear text.
- Session changes announced to other workers over the bus (`App(bus=...)`) carry a hash of the session
  id, not the id itself, so a subscriber to a shared Redis learns no session tokens.
- OpenID Connect discovery checks that the document names the configured issuer.
- The release workflow pins its actions to commits; Dependabot keeps actions and dependencies up to
  date, and CI runs pip-audit.

### Changed
- **Breaking:** limits moved into `App(limits=Limits(...))`: `page_ttl`, `max_pages`, `event_burst`,
  `event_rate`, `max_event_bytes`, `max_request_bytes` and `handler_timeout` are no longer `App`
  arguments. New: `max_new_pages`, `pages_per_session` and `new_visitor_pages`.
- `Stripe.checkout_url` takes the page's context as an optional first argument.
- Examples: the blog refuses to start in production without `BLOG_PASSWORD` (the `rational` password
  works with `--dev` only), sign-in handlers have `@limit`, every social-network list call shares one
  cap (`suggestions` had none), and only one of two simultaneous first sign-ups on the user platform
  becomes administrator.
- Runtime invariants raise exceptions instead of using `assert`, which `python -O` removes.
- No function is more complex than ruff's C901 limit of 10 any more (16 were), and CI keeps it so: the
  event, stream and WebSocket handlers, page serving, the static export, the style property table and
  others are split into named steps.
- The client compiler is a package of modules by concern (`rational.client.compiler.statements`,
  `.expressions`, `.calls`, `.markup`...) instead of one 1,500-line file, and compiles statements and
  expressions through a table of node kinds; imports from `rational.client.compiler` are unchanged, and the
  JavaScript it writes is byte-for-byte the same.

### Fixed
- A style value that is not a `str` (an enum, say) is checked for unsafe characters when it is
  compiled, also for properties with a list of known keywords.
- Docs that said more than the code does: the OAuth `nonce` (checked for Apple only), Stripe webhook
  replays within the five-minute window, "about the same time" for account emails, the CSP (same-origin
  scripts and nonced styles), and the size of `islands.js` on pages with client components.

## [0.5.0a1] - 2026-11-23

Everything run on Linux (Debian 13) and Windows 11, with what that turned up fixed: clean shutdown
with open pages, `--dev` on Windows running `on_shutdown` hooks, root paths on the app's own links,
connections that survive a database or Redis restart, and corrected docs.

### Added
- The docs have a logo: the owl of Athena, in the sidebar and as the favicon, with link and highlight
  colours to match; the README shows it too.
- `from rational.backend import Repository`, as the docs use it (it was only in
  `rational.backend.database`).
- Windows and macOS: `--dev` logs a warning the first time a URL under `app.static` is spelled with
  other capitals than its file (`/static/Logo.svg` for `logo.svg`). It works there, and is a 404 once
  deployed on Linux.

### Changed
- On every OS, `rational db revision --autogenerate` now refuses an app whose database metadata has no
  tables, and says to pass `Database(url, metadata=Base.metadata)`. Compared with no tables, it wrote
  an empty revision, or one that drops every table the app had already created.
- Under `--root-path` (or mounted in another ASGI app) and in `--export --root-path`, the app's own
  root-relative URLs get the prefix too: links, images, forms and other URL attributes (`/about` becomes
  `/my-repo/about`), `app.static` files, the favicon and the error page's home link, in server-rendered
  HTML, page updates and client components. Absolute, `//host`, relative and `#fragment` URLs, and ones
  that already start with the prefix, are left alone. `--relative` makes them relative (`../about`). An
  exported GitHub Pages project site now works; before, only the framework's own assets were prefixed.
- Engines made by `Database` (so also `SQLSessionDriver`) check a pooled connection before use
  (`pool_pre_ping`, except with `NullPool`), and the Redis clients made from a URL by
  `RedisSessionDriver`, `RedisJobStore` and `RedisBus` let redis-py check theirs again (its
  "maintenance notifications", on by default, turned that check off). The first request after a restart
  of Redis or Postgres answered 500.

### Fixed
- Stopping no longer waits for open pages: on SIGINT or SIGTERM the app ends its live update streams
  at once (browsers reconnect to the next process) and refuses new ones. With one tab open, a stop took
  the whole 30-second graceful timeout and logged a `CancelledError`, so `docker stop` and short systemd
  stop timeouts killed the app before its `on_shutdown` hooks ran. It now takes well under a second.
- Linux: `kill`, systemd and `docker stop` stop the `--dev` app too. SIGTERM and SIGHUP sent to the
  reload supervisor used to leave its child serving on the port.
- Windows: a `--dev` restart lets the app shut down its way, so its `on_shutdown` hooks run; it was
  ended at once. Ctrl+Break sent to the reload supervisor stops the app too. On every OS the app gets
  10 seconds to stop before it is killed (it was 5).
- `--dev` no longer fills the request log with the live-reload check each open page makes every second.
- Linux: hot reload falls back to polling when inotify refuses (`fs.inotify.max_user_watches`, a folder
  this user cannot read), and the poller never walks into `.venv`.
- Linux: dev error pages point at your line for an app under `/usr` (`/usr/src/app`), and Debian's
  `dist-packages` count as library code.
- Linux: `I18n.from_directory` loads catalogues named `*.JSON`, as it does on Windows.
- Workers forked from a process that had already imported the app (`gunicorn --preload`) took each
  other's socket room messages and live-session changes for their own and dropped them; each process
  now signs what it puts on the bus with its own id.
- The examples and the tutorial project pass `metadata=Base.metadata` to `Database`, so their first
  autogenerated migration creates their tables (it was empty, on every OS).

## [0.4.0a2] - 2026-11-02

A full audit: fixes for what it found, and the features it found half done. Three of the bugs
(a Redis bus that could hang the server, sockets subscribing twice, the session id in form pages)
came with changes that were never released.

### Security
- Signed values, tokens, Stripe signatures and OAuth states with non-ASCII characters are refused
  instead of causing a 500 (`rational.security.same_text`).
- Request bodies are limited: `App(max_request_bytes=...)`, 10 MiB by default, answers 413.
- A page with `auth="required"` no longer runs events, opens streams or resumes for a visitor who
  has signed out meanwhile: the browser reloads and goes to the login page.
- `Socket.auth = "required"` is checked with every message, when the session changes and every
  `recheck_seconds` (30), so signing out closes the connection, even from another worker.
- `HumanCheck` binds its token to the page view, so the session id never reaches the page.
- `verify_password(password, None)` does the same work as a real check, and `Accounts` never waits
  for a mail server, so timing does not tell who has an account.
- Cookie names starting with `rw_` are all reserved, `rw_oauth` included. Rate limit keys are hashed,
  which also keeps session ids out of the store. Provider secrets stay out of `repr`.
- A WebSocket `Origin` that is not a URL is refused instead of raising.

### Added
- `ahash_password` and `averify_password`, which hash on a small pool of threads. `Accounts.reset`
  and the user-platform example use them, so hashing no longer blocks the event loop.
- `app.csp_sources`: origins to add to the Content-Security-Policy, by directive. hCaptcha now gets
  the `style-src` and `connect-src` it needs.
- `Stripe(base_url=...)`, for site paths in `checkout`, `portal` and `checkout_url`.
- `Router.socket` and `Router.on_shutdown`; `App.box(salt)`; `Retry-After` on 429 for pages and
  `@remote` methods; `task` and `socket` kinds for `app.on_error`, and `ErrorInfo.context` is now
  actually set.
- A browser event refused because the CSRF token changed (a sign-in in another tab) fetches the new
  token and is sent again, once; one refused because the session changed reloads the page.

### Changed
- `scrypt` now uses n=2^14, r=8, p=5 (16 MiB per password, an OWASP-listed setting) instead of the
  128 MiB of n=2^17. Passwords hashed with stronger settings still verify, and
  `password_needs_rehash` says to upgrade them.
- `jobs.every()` runs at the start of each interval only: no longer at startup or on every restart.
- Messages to a `Socket` go through a per-connection queue (`queue_size`, 256). `send` no longer
  waits for the client, and a client that stops reading is disconnected (1013).
- The CAPTCHA script loads only on pages with a `HumanCheck`, and client navigation loads those in
  full. `Captcha` no longer adds to `app.scripts`.
- `Repository.page` orders by primary key unless told otherwise, so pages cannot repeat rows.
- `Stripe` and `StripeError` are not importable from `rational` (a change after 0.4.0a1 that was
  never released): batteries are imported from their modules.
- Removed `app.frame_origins`, `app.extra_script_origins`, `app.style_origins`, `app.script_origins`,
  `app.housekeeping`, `http.security_headers`, `StyleSheet.css`, `PageResumer.forget`.
- The session-mismatch refusal now has the code `session` instead of `forbidden`, so that a handler
  raising `Forbidden` shows its error.

### Fixed
- A `Socket` client could block every other member of its room, binary frames closed the connection
  with an error, and a failing bus could skip `disconnect()`.
- The Redis bus spun at 100% CPU after the last unsubscribe, lost track of failed subscribes and
  leaked its client on close. Two joins at once subscribed a room twice.
- A render that fails after an event answers as a failed event instead of plain text, a `Redirect`
  or `RationalError` from it works, and the page recovers. Failed `unmount()`s are logged, and
  `async def unmount` is refused; static pages and failed renders now unmount what they mounted.
- `If-None-Match` handles lists and `*`, and the document is not built for a 304. Pages for one
  visitor and pages not served as 200 never answer 304.
- `url_for` percent-encodes parameters, generators work as `paths=`, and a parameter named like a
  `Page` setting gets a clear error.
- Workers and schedules survive a job store outage, `Jobs.stop()` no longer waits out its grace
  period because of a schedule, and unreadable job records are dropped.
- Stripe: site paths were prefixed twice under a sub-path, booleans were sent as `True`, an answer
  without a URL crashed, and customer ids could change the request path.
- OAuth: a provider that cannot be reached, or that answers nonsense, shows an error page; only
  form-post providers accept POST callbacks; `on_login` may refuse with a `RationalError`; the flow
  cookie works under a sub-path; Apple's client secret lasts five minutes and a wrong key type is a
  clear error.
- Mail: `html_to_text` decoded entities twice and could drop trailing text, SMTP could hang in DNS
  naming the machine, Resend got empty recipient lists, and emails kept runtime markers.
- HTTP helper: nonsense answers and protocol errors raise `HTTPError`, and answers are capped at 8 MiB.
- `ModelForm(disabled=True)` reaches selects and textareas. `State(query=...)` refuses `nan`/`inf`.
- A snapshot save that failed earlier no longer looks like another worker moving on, and page-scoped
  state that no longer fits the code reloads the page, logged without a stack trace.
- `SQLSessionDriver` stores expiry at full precision, and a failed sweep no longer fails the write.
- `--dev` and `--prod` no longer hang forever on open streams when stopping
  (`timeout_graceful_shutdown`), the poller tolerates deleted files, and an import error in the app
  is not blamed on Alembic.

### Performance
- Rendering: handler signatures are inspected once per function (a decorator's wrappers no longer
  share annotations), `Text` skips building an empty `Style`, static pages skip a tree copy.
- `@computed` values are invalidated by changes on their own page and session, not by every change
  in the process.
- Sweeps stop at the first live entry and run once a minute in the background, instead of on every
  500th page request. `MemoryJobStore.claim` uses a heap. Log records nobody reads are not built.

## [0.4.0a1] - 2026-10-29

Completes the production batteries: Apple sign-in, Stripe, error hooks, secret-key rotation,
per-page HTTP control, cacheable pages with client components, URL query state, safe snapshot
restore after deploys and Postgres sessions. The Redis and SQL code now runs against real servers
in CI.

### Added
- Sign in with Apple (`rational.oauth.apple(client_id=..., team_id=..., key_id=..., private_key=...)`):
  the client secret is an ES256 JWT signed for every token request, the callback arrives as a
  cross-site form POST and the identity (and the first sign-in name) is read from the ID token,
  whose issuer, audience, expiry and nonce are checked. Needs HTTPS and the `rational[crypto]`
  extra. Every provider's sign-in state now lives in a short-lived signed cookie instead of the
  session (`SameSite=None; Secure` for Apple's cross-site POST). `Provider` gained `secret()` (per-request client secrets),
  `pkce=False` and `response_mode` for providers that deviate from the redirect + PKCE flow.
- Stripe (`rational.stripe`): `Stripe(app, secret_key=...)` with no SDK — `checkout_url(...)`
  signs the parameters into a link that creates the Checkout Session on click (no API call while
  rendering), `checkout(...)`/`portal(...)`/`customer(...)` call the REST API directly, and
  `@stripe.handler` receives only webhook events whose `Stripe-Signature` header verifies against
  the exact raw body (stale or mismatched signatures are rejected before any handler runs; any
  of several `v1` signatures is accepted while the endpoint secret is rolled). Without
  `webhook_secret`, every webhook call is refused.
- `app.on_error` hooks (`rational.errors.ErrorInfo`): one registration receives the unhandled
  exceptions of pages, event handlers, `@remote` methods and jobs, with the kind, request and
  per-kind detail (handler, service/method, job and attempt). Exceptions raised by a hook are
  logged and discarded, so reporting can never break error handling.
- Secret-key rotation: `App(secret_key=..., old_secret_keys=[...])` signs cookies and tokens with
  the newest key while the older ones still verify, so a key change logs nobody out and breaks no
  link: cookies, reset and sign-in links, form checks and checkout links all use `app.signer(salt)`.
  `RATIONAL_OLD_SECRET_KEYS` sets the old keys from the environment. `Signer`, `Box` and `Tokens` take
  `extra_secrets=` for the same behaviour anywhere.
- Per-page HTTP control: `Page.status`, `Page.cache_control` and `Page.etag` (class attributes
  or set in `mount()`). A matching `If-None-Match` (strong or weak) is answered with `304`.
  Pages that load the browser runtime stay `no-store` (they carry a visitor's page id and CSRF
  token), and a response that sets a cookie is never publicly cached.
- Cacheable pages with client components: a page that sets `cache_control` leaves the CSRF token
  out of its HTML, and `rational.call` fetches it from `/_rational/csrf` (and retries) the first
  time a call is refused for lack of one.
- `State(..., query="q")`: state kept in the page URL (read on load, replaced on change, dropped at
  its default), for search and filter pages that are shared, bookmarked and resumed.
- Snapshot restore checks saved state against the deployed components (class, `State` names and
  value types); anything that no longer fits makes the browser reload the page instead.
- `SQLSessionDriver`: sessions, page snapshots and rate-limit counts in a SQL database through
  SQLAlchemy (Postgres in production, SQLite in tests), with compare-and-swap as one guarded
  `UPDATE`. CI now runs the Redis and SQL drivers and the Redis job store against real Postgres
  and Redis servers.

## [0.3.0a1] - 2026-10-29

Production batteries: background jobs, email, account emails, SEO, bot protection and sign-in
with other providers, plus static export for existing sites.

### Added
- Static sites that already exist can be rebuilt exactly: routes ending in `.html` export under
  that name; `@app.page(path, paths=[...])` exports one page per path-parameter value;
  `export_site(relative=True)` / `--relative` links assets relative to each page;
  `not_found=False` / `--no-404` skips the 404 page (a page at `/404.html` replaces it);
  `App(theme=None)` drops the theme stylesheet; `App(favicon=False)` writes no icon link.
- `Page.lang`, `Page.dir`, `Page.favicon`, `Page.head_start` and `Page.head_end`, settable on the
  class or in `mount()`.
- Background jobs (`rational.jobs`): `@jobs.job(retries=...)`, `enqueue`, `enqueue_in`,
  `@jobs.every(...)` schedules that run once per interval across workers; in memory or in Redis
  (`RedisJobStore`), at-least-once with leases.
- Email (`rational.mail`): `Mailer` sends components as HTML email with inline styles and a
  plain-text version, through `SMTP`, `Resend` or `Postmark` (`Console` and `Memory` for
  development and tests), now or in the background through jobs.
- Account emails (`rational.accounts`): subclass `Accounts` with four lookups to get password
  reset (single-use links), email verification and one-time sign-in links, with no account
  discovery and at most one message per address a minute. `Mailer` also sends element trees.
- SEO (`rational.seo`): `Seo(app, site_url=...)` adds canonical URLs, Open Graph and Twitter
  tags, `hreflang` alternates, JSON-LD (`structured(...)`) and `noindex` to pages, and serves
  `/sitemap.xml` (with `paths=` routes) and `/robots.txt`; a static export writes both. Pages gain
  `image`, `canonical`, `noindex`, `alternates` and `structured_data`; a `{lang}` path parameter
  sets the page's language.
- Bot protection (`rational.bots`): `@limit("5/minute", per=...)` for pages, event handlers and
  `@remote` methods (HTTP 429, memory or Redis counters); `HumanCheck()` + `@human` for forms
  (honeypot, signed timing); `Captcha(app, "turnstile" | "hcaptcha" | "recaptcha", ...)` with
  server-side verification and CSP `frame-src`. `TestClient.submit` sends hidden fields like a
  browser; `PageView.click` takes `check=`.
- Sign-in with other providers (`rational.oauth`): `OAuth(app, base_url=..., on_login=...)` with
  `google`, `github`, `microsoft` and any OpenID Connect `oidc(...)` provider; one-time state,
  nonce and PKCE, ending in `session.login`.

### Changed
- `MemorySessionDriver` drops expired keys as it goes, not only when they are read again.
- `Page.title` and `Page.description` can be set in `mount()` (they are no longer class variables).
- Pages without the browser runtime have no `<style>` element unless they use styles, and no
  `data-rw-c` attributes; with `theme=None`, `<html>` has no `data-theme`.
- Releases no longer install a browser: the browser tests run in CI on the same commit, and the
  Playwright install depends on an Ubuntu package mirror that can stall for many minutes.

## [0.2.0a1] - 2026-10-26

The 0.2 series starts here. Its features shipped first in 0.1.0a5 (below) and are large enough to
need a new minor version: from here on, API changes come with a new minor version.

- **Client components**: Python compiled to JavaScript, rendered first by the server.
- **Reactivity**: `@computed`, `@watch`, two-way `bind`, `provide`/`inject`, view transitions.
- **Batteries**: passwords, JSON Web Tokens, signing and encryption, cookies, a typed
  `Repository`, `@app.socket` websockets with rooms.
- **Sessions**: safe across workers (compare-and-swap with merge) and against fixation.
- **Releases**: the version comes from the git tag.

### Changed
- Linux CI runs on `ubuntu-24.04` rather than `ubuntu-latest`, so runner upgrades cannot change or
  stall the build (Ubuntu 26 package mirrors held Playwright installs for over ten minutes).
- Docs deploy from `main` only, and a new deploy no longer cancels one in progress.

## [0.1.0a5] - 2026-10-26

### Added
- `rational.security`: scrypt password hashing (`hash_password`, `verify_password`,
  `password_needs_rehash`), JSON Web Tokens (`Tokens`, HS256 only, expiry and issuer checks, and a
  bearer-token `authenticator` for `app.authenticate`), tamper-proof `Signer` values and AES-GCM
  `Box` encryption (`pip install "rational[crypto]"`). Standard library only, except `Box`.
- App cookies: `ctx.cookies.get/set/delete`, plain, signed or encrypted, with safe defaults;
  `App(secret_key=...)` / `RATIONAL_SECRET_KEY`.
- `Repository(db, Model)`: typed CRUD and `page()` pagination, each call in its own transaction.
- WebSockets: `@app.socket(path)` with `Socket` classes (validated JSON messages, origin, session and
  auth checks, size and rate limits) and rooms that reach every worker through the bus.
- A "batteries" guide: auth, tokens, secrets, cookies, data, sessions and live connections.
- Reactivity: `@computed` (derived values cached until their state changes, with correct dependencies
  for every reader), `@watch("name")` (batched, sync or async reactions that run before re-rendering),
  `bind=self.bind("name")` two-way binding on `Input`, `Textarea`, `Select` and `Checkbox` (typed,
  ignores input that is not valid yet), and `self.provide()` / `self.inject()`. All but provide/inject
  also work in client components.
- `App(view_transitions=True)` animates page changes (cross-document and client navigation).
- Docs: a capability map for developers coming from Vue.
- Client components: `ClientComponent` subclasses are written in a checked subset of Python and
  compiled to JavaScript, so their event handlers run in the browser with no request. The server
  renders them first (real HTML before any script), then the browser hydrates them. They support
  props (including callbacks), JSON state, `mount()`/`hydrated()`, `await self.remote(Service.method, ...)`,
  nested client components, server components passed in as children, and the existing primitives and
  styles, which are traced at compile time. Unsupported code is a compile error naming the file and
  line. Python semantics (truthiness, `==` on lists, `//`, `%`, negative indexes, `str()`, format specs,
  common `str`/`list`/`dict` methods) are kept; a browser test checks the compiled code against Python
  value by value. Pages that only use client components need no session and can be statically exported.
  The extra runtime (`islands.js`, about 10 KiB gzipped) loads only on pages that use them.
- Browser tests run on any Playwright engine via `RATIONAL_BROWSER` (chromium, firefox, webkit); CI runs
  all three. Firefox and WebKit have not been run locally.
- `tests/browser/test_a11y.py`: structural accessibility checks (lang, title, one `<main>`, labels,
  names, duplicate ids, ARIA references, visible focus). Not a full audit; contrast is not measured.
- `App(bus=MemoryBus() | RedisBus(...))`: workers announce session changes so `live_session` pages
  update across workers. `app.bus` is available for custom channels.
- Resumable pages: `App(page_snapshots=driver)` rebuilds a page the server no longer holds from a saved
  JSON snapshot (eviction, restart, another worker). `PersistentSessionStore` now carries JSON-compatible
  session-scope state. `Database(serverless=True)` uses `NullPool`. New "Serverless and ASGI hosts" page.
- `js.optimistic(*ops)`: apply client operations immediately, with rollback when the event fails.
- `App(websocket=True)`: server push over a same-origin, session-checked WebSocket with SSE fallback;
  new `websockets` extra.
- `App(adapter=bootstrap() | tailwind(...), stylesheets=, scripts=)` with `Asset` (integrity, https-only),
  CSP origins for external assets, and `cx()` for class names.
- `Suspense` and `Skeleton`: respond with a fallback immediately and push slow content when ready;
  `data-rw-busy` on `<html>` plus a progress bar while events are in flight.
- Migrations: `rational db init|revision|upgrade|downgrade|current|history` drives Alembic from the
  app's `Database` (no `alembic.ini`), plus `await db.upgrade()` and `Database(metadata=...)`.
  Install with `rational[migrations]`.
- Internationalization: `App(i18n=I18n(...))`, `self.t()` / `ctx.t()` with params and plurals, locale
  negotiation (cookie, `Accept-Language`), `<html lang>`, `js.set_locale()`.
- Fine-grained patches: after an event the server diffs each re-rendered component against its
  previous tree and sends text/attribute edits (or a morph of the smallest changed subtree) instead
  of the whole component, so client-side `js.*` changes survive unrelated updates. Turn off with
  `App(fine_patches=False)`.
- `rational new NAME` scaffolds a small runnable project (app, page, test, README, requirements).
- Persistent sessions: `App(session_store=PersistentSessionStore(driver))` keeps the CSRF token and
  `session.data` (JSON, never pickle) outside the process, through a five-method async
  `SessionDriver` (`get`, `set`, `cas`, `touch`, `delete`). Ships `RedisSessionDriver`
  (`pip install "rational[redis]"`) and a memory driver. Logins and API calls then work on any
  worker and survive restarts; logout is seen everywhere. Writes are compare-and-swap: concurrent
  changes from two workers are merged key by key, and a logged-out session is never written back.
- `SessionBackend` gained async `load`, `rotate` and `save` hooks (trivial for the in-memory store).
- `rational.local_path(value, default="/")` for `?next=` style redirect targets.
- `rational.call(service, method, args, {verb, path})` reaches GET and custom-path `@remote` methods.
- `ModelForm(Model, on_submit=...)`: a form generated from a Pydantic model (labels, help text, HTML
  constraints, selects for enums and literals, pre-filled values, server-side errors).
- Components `Modal` (native `<dialog>`), `Tabs`, `Table`, `Toast`, `Toasts`, `Menu` and `MenuItem`.
  Modal, tabs, menus and toast dismissal run in the browser with no round trip; tabs and menus
  have arrow-key navigation.
- More browser-local `js.*` operations: `show`, `hide`, `toggle`, `remove`, `set_text`, `set_value`,
  `copy`, `scroll_to`, `open_dialog`, `close_dialog`. Browser tests now cover them in real Chromium.
- Handler time limits: `App(handler_timeout=seconds)` and the `@timeout(seconds | None)` decorator.
  A handler or remote method that overruns answers `504` with code `timeout`.
- Optional thread offload for synchronous handlers: `App(sync_handlers="thread")` and the
  `@threaded` / `@threaded(enabled=False)` decorators. The default stays `"loop"`.
- A concurrency guide (`docs/concurrency.rst`).
- API-only apps: `App(api_only=True)` serves just the `@remote` services (no pages, runtime script or
  sessions needed), and `App(cors_origins=[...])` lets listed browser origins call the API prefix
  with a bearer token. Credentials are never allowed cross-origin.
- Live sessions: `App(live_session=True)` pushes session-data changes made in one tab to the other
  tabs of the same browser over the stream, with no click needed. Off by default.
- Client-side navigation: `App(client_nav=True)` swaps same-origin links in place (history, title,
  focus and styles handled), and falls back to a normal load on any failure. Events `rw:navigating`
  and `rw:navigated` are fired on `document`.
- Background tasks: `Component.run_task(async_fn, *args)` runs work for as long as the component is
  mounted, and the state it changes is pushed to the browser over a server-sent-events stream
  (`GET /_rational/stream`). Tasks are cancelled on unmount and when the page expires.
- Protocol: responses carry a `seq` number, so the browser applies pushed and event-driven patches in
  render order, and reloads if a reconnect shows it missed a batch.

### Changed
- The version comes from the git tag (hatch-vcs): tagging `vX.Y.Z` releases X.Y.Z and the docs show
  it; releases no longer fail because `__version__` was not bumped.
- Tests enforce 90% branch coverage and a 60-second limit per test; CI jobs stop after 20 minutes.
- Resumable pages work without sticky routing: a worker whose copy of a page is older than the
  browser's rebuilds it from the snapshot instead of answering 409, and snapshot writes are
  compare-and-swap, so two workers cannot both advance one page.
- Live-session sync across workers uses one bus channel (`rational:sessions`) per worker instead of
  one subscription per session, which grew without bound.
- `Checkbox` takes `help=` and `error=` like the other fields (and `ModelForm` passes them); its
  root is now a `<div>` wrapping the label row and the messages.
- `Redirect` raised by an event now also follows `http(s)` URLs on other origins (a payment page,
  say), as it already did during a page render.
- Badges use darker `success_text`, `warning_text` and `danger_text` theme tokens for AA contrast.
- The style compiler's cache is a bounded LRU.
- The repository has no npm files any more (`package.json`, lockfile, `node_modules`): CI checks the
  browser runtime with `node --check` and `npx eslint@10.12.0` using a self-contained config.
  GitHub workflow tokens are read-only by default.

### Fixed
- Form fields had no visible keyboard focus in Safari/WebKit; they now use the theme's focus ring.
- A login in an event handler with a persistent session store answered with the old CSRF token, so
  the next event failed with 403.
- Session rotation state was kept on the shared `App` object, so concurrent requests could rotate
  each other's sessions.
- A request that failed after `session.login()` stored the signed-in session under the old,
  pre-login id before rotating it.
- A component that read `context.user` before any session existed never re-rendered after a login.
- An empty custom session store that defines `__len__` was silently replaced by the default store.
- A `CSRF` header with non-ASCII characters crashed the request instead of failing the check.
- The redirect to `login_path` did not encode `next` and dropped the query string.

### Security
- `srcdoc` is rejected like `on*` attributes; `data` is checked as a URL attribute.
- `js.set_attr` and `js.toggle_attr` apply the renderer's attribute rules (they could set
  `onclick`, `srcdoc` or a `javascript:` URL before).
- `Redirect` refuses `javascript:`, `vbscript:` and `data:` targets; `self.navigate()` refuses
  whitespace and backslash tricks; the examples' `safe_next` helpers, which let `/\host` and
  `/<TAB>/host` through as open redirects, are replaced by `local_path`.
- `js.set_theme` checks its argument before it reaches a cookie.

## [0.1.0a2] - 2026-10-22

### Added
- Static export: `python app.py --export DIR` (and `rational.export.export_site`) writes the
  app's static pages, theme CSS, mounted static directories and a `404.html` as plain HTML for
  any static host, skipping interactive, authenticated and parameterised pages with a reason.
- A `media` example and walkthrough covering local and remote images, multiple favicon sources,
  internal and external links, video sources, and embedded PDF documents through `h()`.
- Structured request logging and telemetry through `app.logging`: request IDs, request and event
  timings, slow-render warnings, and optional OpenTelemetry spans.
- A broken app no longer kills the dev server: import failures and failing startup hooks serve the
  readable error page instead (with live reload, so the browser recovers once you save a fix).
  `rational.cli.TargetError` replaces the `SystemExit` raised for unusable targets.

### Changed
- Examples and the tutorial project use a new layout: `app.py`, `settings.py`, `models/`,
  `services/` and `views/{styles,components,pages}`. Imports are relative inside a layer and
  absolute across layers (`from views.styles import X`).
- Development tooling: CI enforces 88% branch coverage and lints the browser runtime with ESLint
  (`npm ci && npm run lint:js`).

### Fixed
- Sessions are finalized (including id rotation) on handled error and failure responses.
- Page renders, remote service calls and events for one session are serialized, so shared session
  state no longer races across pages.
- Replayed or stale events are rejected with HTTP 409 `stale_revision` and a reload action instead
  of running twice.
- The declared minimum dependency versions (FastAPI 0.110, Pydantic 2.6, Uvicorn 0.27) work; CI
  tests them.
- Every response, including framework assets and the API, carries baseline security headers
  (`X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`).
- The `docs` extra installs the optional dependencies the API reference imports.
- Documentation no longer claims runtime validation of component prop values (annotations are
  static typing hints) and states that multi-worker deployments need sticky routing.

## [0.1.0a1] - 2026-10-22

First public alpha.

### Added
- Component model: `Component`, `Page`, props from annotations, `State` with component, page
  and session scopes, dependency tracking, keyed identity, async `mount()`/`render()`.
- Safe node IR and deterministic HTML serializer (escaping, tag/attribute/URL validation).
- Typed `Style` objects compiled to hashed, deduplicated CSS classes; pseudo-states,
  viewport breakpoints, container queries; four theme presets with light/dark/system modes.
- Primitives: text, headings, buttons, links, images, layout, cards, accessible form controls.
- HTTP event protocol v1 with DOM morphing, CSRF, session binding, payload validation,
  rate and size limits, stale-handler resynchronization.
- `Service` and `@remote`: a typed JSON API under `/api` with OpenAPI docs.
- Async SQLAlchemy integration (`Database`, `Model`).
- `python app.py --dev` (supervised hot reload, live browser reload, readable error pages
  and overlays) and `--prod` (single origin, proxy-aware); `python -m rational`.
- `rational.testing.TestClient`, Playwright browser tests, benchmarks, Sphinx documentation.
- `Router` for declaring pages, services and startup hooks in their own modules (`App.include`).
- Swagger UI at `/api/docs` that sends the session's CSRF token, so "Try it out" works when signed in;
  `App(description=..., version=...)`, API tags from service docstrings.
- `FieldError` for business-rule errors shown under form fields; validator messages without the
  "Value error, " prefix.
- `Badge` and `Avatar` primitives; `js.confirm()` to ask before a server event.
- `rational.testing` finds controls by accessible name (`aria-label`, then text).
- Examples, each laid out as a project: hello, counter, dashboard, cv-portfolio, todos, blog,
  user-platform, marketplace, social-network.
- Documentation: a step-by-step tutorial (tested), example walkthroughs, a project-structure guide,
  GitHub Pages and Read the Docs publishing.
