API reference
=============

What this page lists stays: see :doc:`stability`. The framework has more methods than these, which it calls itself.

Application
-----------

.. autoclass:: rational.App
   :members: page, socket, service, include, endpoint, url_for, on_startup, on_shutdown, on_error, authenticate, roles, signer, box, secret_key, static, run

   An app also has these attributes: ``db``, ``bus``, ``storage``, ``limiter``, ``limits``, ``health``, ``metrics``,
   ``logging``, ``fastapi``, ``scripts``, ``csp_sources`` and ``min_form_seconds``.

.. autoclass:: rational.Limits

.. automodule:: rational.limits
   :no-members:

.. autoclass:: rational.Router
   :members: page, socket, service, on_startup, on_shutdown, include

.. autoclass:: rational.Context
   :members:
   :exclude-members: apply_cookies, discard_session, release_request, require_app, set_user

.. automodule:: rational.access
   :members: role, permission, requires

Components
----------

.. autoclass:: rational.Component
   :members: render, mount, unmount, context, app, use, bind, provide, inject, t, touch, refresh, navigate, run_js, run_task

.. autoclass:: rational.Page
   :members: title, description, lang, dir, favicon, head_start, head_end, root_style, image, canonical, noindex, alternates, structured_data, og_type, published_time, modified_time, status, cache_control, etag, request

.. autoclass:: rational.State

.. autoclass:: rational.Binding
   :members: value, set

.. autoclass:: rational.computed

.. autofunction:: rational.watch

.. automodule:: rational.components.suspense
   :members: Suspense, Skeleton

.. automodule:: rational.components.boundary
   :members: ErrorBoundary
   :exclude-members: caught

Primitives
----------

.. automodule:: rational.components.basic
   :members: Text, Heading, Button, ButtonLink, Link, Image, Badge, Avatar, button_style

.. automodule:: rational.components.layout
   :members: Stack, Row, Column, Grid, Card, Container, Spacer, Divider, Header, Nav, Main, Section, Article, Aside, Footer, Disclosure

.. automodule:: rational.components.forms
   :members: Form, Input, Textarea, Select, Checkbox, FileInput

.. automodule:: rational.components.pickers
   :members: RadioGroup, CheckboxGroup, DatePicker, Combobox

.. automodule:: rational.components.datagrid
   :members: DataGrid, GridColumn, GridView, grid_view

.. automodule:: rational.components.lists
   :members: VirtualList
   :exclude-members: scrolled

.. automodule:: rational.components.sortable
   :members: SortableList

.. automodule:: rational.components.modelform
   :members: ModelForm

.. automodule:: rational.components.overlay
   :members: Modal, Tabs, Table, Toast, Toasts, Menu, MenuItem

.. _api-events:

Events
------

.. automodule:: rational.events
   :members: Event, js, throttle, ClientOp

.. automodule:: rational.eventdata
   :members: Pointer, KeyPress, Scroll, Touch, TouchPoint, Drag, Modifiers, EventData

Styling
-------

.. autoclass:: rational.Style
   :members: items

.. autoclass:: rational.styling.style.StyleError

.. autoclass:: rational.Theme
   :members: with_colors, css

.. autoclass:: rational.Breakpoint

.. automodule:: rational.assets
   :members: Asset, FontFace, Adapter, tailwind, bootstrap, cx

Client components
-----------------

.. autoclass:: rational.ClientComponent
   :members: remote, hydrated

.. autoexception:: rational.client.ClientCompileError

.. autoclass:: rational.client.Ref
   :members: current

.. autodata:: rational.client.browser
   :annotation:

.. autofunction:: rational.client.npm

.. autofunction:: rational.client.js_module

.. autofunction:: rational.client.new

.. autodata:: rational.client.JSValue
   :annotation:

.. autoexception:: rational.client.BrowserOnlyError

Services and data
-----------------

.. autoclass:: rational.backend.Service
   :members:

.. autofunction:: rational.backend.remote

.. autoclass:: rational.backend.database.Database
   :members:
   :exclude-members: migration_engine

.. automodule:: rational.backend.migrations
   :members: init, revision, upgrade, downgrade, current, history, MigrationError

Sessions
--------

.. autoclass:: rational.session.Session
   :members: user, login, logout

.. autoclass:: rational.session.SessionBackend
   :members:

.. automodule:: rational.stores
   :members: PersistentSessionStore, RedisSessionDriver, SQLSessionDriver, MemorySessionDriver, KeyValueStore,
      claim_once

Files
-----

.. automodule:: rational.storage
   :members: Storage, LocalStorage, UploadedFile
   :exclude-members: bind, headers, key_for, locate, model_config

.. automodule:: rational.s3
   :members: S3Storage, StorageError

.. automodule:: rational.filetypes
   :members: TypeRules, check_type, extension_type, sniff, clean_name, UnsupportedTypeError

Bus
---

.. automodule:: rational.bus
   :members: Bus, MemoryBus, RedisBus

.. automodule:: rational.postgresbus
   :members: PostgresBus

Security, cookies and sockets
-----------------------------

.. automodule:: rational.security
   :members: hash_password, verify_password, ahash_password, averify_password, password_needs_rehash, same_text, Tokens, Signer, Box, InvalidToken

.. autoclass:: rational.cookies.Cookies
   :members: get, set, delete

.. autoclass:: rational.Socket
   :members: connect, receive, disconnect, send, join, leave, publish

.. autoclass:: rational.backend.database.Repository
   :members:

.. automodule:: rational.admin
   :members: Admin
   :exclude-members: diagram, heading, title_of

.. automodule:: rational.diagrams
   :members: erd, uml, write_diagrams, Diagram, Entity, Relation, KINDS

Jobs and email
--------------

.. automodule:: rational.jobs
   :members: Jobs, Job, JobStore, MemoryJobStore, RedisJobStore

.. automodule:: rational.mail
   :members: Mailer, Email, SMTP, Resend, Postmark, Console, Memory, html_to_text, render_email

.. automodule:: rational.accounts
   :members: Accounts

.. automodule:: rational.notifications
   :members: Notifier, Notification, NotificationBell, NotificationStore, MemoryNotificationStore, SQLNotificationStore

.. automodule:: rational.webpush
   :members: WebPush, PushError, new_vapid_key
   :exclude-members: to_json

.. automodule:: rational.passkeys
   :members: Passkeys, Passkey, PasskeyError
   :exclude-members: to_json

.. automodule:: rational.twofactor
   :members: TwoFactor, Verified, new_secret, totp, new_recovery_codes, hash_recovery_code

.. automodule:: rational.health
   :members: Health, ping
   :exclude-members: install, live, ready

.. autoclass:: rational.Logging
   :members: configure, record

.. automodule:: rational.metrics
   :members: Metrics, Counter, Gauge, Histogram
   :exclude-members: job_finished, rate_limited

.. automodule:: rational.cache
   :members: cached, invalidate, invalidate_all, LRUMemoryStore

.. automodule:: rational.seo
   :members: Seo, structured
   :exclude-members: head, robots, sitemap

.. automodule:: rational.oauth
   :members: OAuth, OAuthUser, Provider, google, github, microsoft, oidc

.. automodule:: rational.bots
   :members: limit, Limiter, human, HumanCheck, Captcha, TooManyRequests, NotHuman
   :exclude-members: now, to_json

.. automodule:: rational.stripe
   :members: Stripe, StripeError

Errors and redirects
--------------------

.. automodule:: rational.errors
   :members:
   :exclude-members: to_json

.. autofunction:: rational.local_path

Internationalization
--------------------

.. autoclass:: rational.I18n
   :members: from_directory, locales, translate

.. automodule:: rational.messages
   :members: Message, localize

.. automodule:: rational.pwa
   :members: Pwa, Icon
   :exclude-members: as_json, head, manifest, manifest_json, offline, registration, worker, worker_config

.. automodule:: rational.content
   :members: Collection, Entry, Heading, ContentError, slugify

.. automodule:: rational.formatting
   :members: format_number, format_percent, format_date, format_time, format_datetime

.. automodule:: rational.plurals
   :members: plural_category, ordinal_category

.. automethod:: rational.context.Context.localize

Concurrency
-----------

.. autofunction:: rational.timeout

.. autofunction:: rational.threaded

.. autoclass:: rational.HandlerTimeout

Rendering
---------

.. autofunction:: rational.h

.. autofunction:: rational.unsafe_html

Running
-------

.. automodule:: rational.cli
   :members: serve, main

.. automodule:: rational.export
   :members: export_site, ExportReport

Testing
-------

.. automodule:: rational.testing
   :members: TestClient, PageView
