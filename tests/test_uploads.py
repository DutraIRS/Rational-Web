"""Uploads end to end, and the attacks on them: what the server enforces when the browser lies.

Every refusal is checked for its status and, as important, for what it leaves behind: no file, no handler call.
"""

import asyncio
import json
import os
from urllib.parse import urlencode

import pytest
from starlette.requests import ClientDisconnect

from rational import App, Button, Column, FieldError, FileInput, Form, I18n, Limits, Page, State, Text
from rational.bots import limit
from rational.storage import FILES_PATH, LocalStorage, UploadedFile
from rational.testing import EventFailedError, TestClient
from rational.uploads import Body

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
HTML = b"<!DOCTYPE html><html><script>alert(document.cookie)</script></html>"
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


class Site:
    """An app with one page: a file input, what its handler received, and a button for other events."""

    def __init__(self, tmp_path, *, accept=("image/*",), max_size=None, rate=None, **limits):
        self.received: list[UploadedFile] = []
        self.store = LocalStorage(tmp_path / "files")
        received = self.received
        self.app = app = App(
            storage=self.store, secret_key="k" * 40, debug=False, limits=Limits(**limits) if limits else None
        )

        @app.page("/")
        class Home(Page):
            names = State(())

            def got(self, file: UploadedFile):
                if file.name == "boom.png":
                    raise RuntimeError("handler exploded")
                if file.name == "reject.png":
                    raise FieldError("photo", "Too small")
                received.append(file)
                self.names = (*self.names, file.name)

            if rate:
                got = limit(rate)(got)

            def other(self):
                pass

            def render(self):
                return Column(
                    FileInput("Photo", accept=accept, max_size=max_size, on_upload=self.got),
                    Text(", ".join(self.names) or "nothing yet"),
                    Button("Other", on_click=self.other),
                )

        self.client = TestClient(app)
        self.view = self.client.open("/")

    @property
    def handler(self):
        return self.view.field("Photo").get("data-rw-on-upload")

    def files(self):
        return sorted(os.listdir(self.store.directory)) if self.store.directory.exists() else []

    def post(self, data=PNG, *, name="a.png", content_type="image/png", csrf=None, headers=None, **params):
        """The request the browser runtime sends, with any part of it replaced."""
        manifest = self.view.manifest
        query = {"page": manifest["page"], "rev": manifest["rev"], "handler": self.handler, "name": name, **params}
        query = {k: v for k, v in query.items() if v is not None}
        sent = {"X-RW-CSRF": manifest["csrf"] if csrf is None else csrf, **(headers or {})}
        if content_type:
            sent["Content-Type"] = content_type
        response = self.client.http.post(manifest["upload"], params=query, content=data, headers=sent)
        manifest["rev"] = response.json().get("rev", manifest["rev"])  # as the browser does
        return response

    def refused(self, response, status, code):
        assert response.status_code == status, response.text
        assert response.json()["error"]["code"] == code
        assert self.received == [] and self.files() == []


@pytest.fixture
def site(tmp_path):
    return Site(tmp_path)


# -- the happy path ------------------------------------------------------------------------------------


def test_a_file_input_renders_its_rule_a_label_and_a_place_for_progress(site):
    field = site.view.field("Photo")
    assert field.get("type") == "file" and field.get("accept") == "image/*"
    assert field.get("data-rw-upload") == '{"accept":["image/*"],"max":null}'
    assert field.get("aria-describedby") and site.view.manifest["upload"] == "/_rational/upload"
    progress = site.view.dom.find_all("ul", data_rw_upload_list="")
    assert progress and progress[0].get("id") == field.get("id") + "-files" and "data-rw-ignore" in progress[0].attrs
    # What the browser says when it refuses a file itself; it fills in the size and the type.
    assert progress[0].get("data-rw-too-large") == "The file is too large (at most {size})"
    assert progress[0].get("data-rw-wrong-type") == "Files of type {type} are not accepted"
    assert site.view.dom.find_all("div", data_rw_field="")  # a handler's FieldError shows in the input's wrapper


def test_the_browsers_own_refusals_are_rendered_in_the_visitors_language(tmp_path):
    app = App(
        storage=LocalStorage(tmp_path),
        secret_key="k" * 40,
        i18n=I18n({"en": {}, "pt": {"rw.upload.type_not_accepted": "Arquivos do tipo {type} não são aceitos"}}),
    )

    @app.page("/")
    class Home(Page):
        def render(self):
            return FileInput("Foto", accept="image/*", on_upload=lambda file: None)

    with TestClient(app) as client:
        client.http.headers["accept-language"] = "pt-BR"
        [progress] = client.open("/").dom.find_all("ul", data_rw_upload_list="")
        assert progress.get("data-rw-wrong-type") == "Arquivos do tipo {type} não são aceitos"
        assert progress.get("data-rw-too-large") == "The file is too large (at most {size})"  # not translated


def test_the_handler_receives_each_file_stored_and_the_page_updates(site):
    reply = site.view.upload("Photo", "holiday.png", PNG, "image/png")
    assert "holiday.png" in site.view.text and reply["rev"] == 1
    [file] = site.received
    assert (file.name, file.content_type, file.size) == ("holiday.png", "image/png", len(PNG))
    assert file.key in site.files() and file.url.startswith(FILES_PATH + "/")
    site.view.upload("Photo", "again.png", PNG, "image/png")  # each file is a request of its own
    assert [f.name for f in site.received] == ["holiday.png", "again.png"]
    assert len({f.key for f in site.received}) == 2 and "holiday.png, again.png" in site.view.text


def test_a_stored_file_downloads_through_its_link_with_safe_headers(site):
    site.view.upload("Photo", "holiday.png", PNG, "image/png")
    response = site.client.http.get(site.received[0].url)
    assert response.status_code == 200 and response.content == PNG
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"].startswith("inline;")
    assert "sandbox" in response.headers["content-security-policy"]


def test_a_file_with_no_declared_type_takes_the_type_of_its_bytes(site):
    site.view.upload("Photo", "x.png", PNG, None)
    assert site.received[0].content_type == "image/png"


def test_a_file_input_works_inside_a_form(tmp_path):
    store, got = LocalStorage(tmp_path), []
    app = App(storage=store, secret_key="k" * 40)

    @app.page("/")
    class Home(Page):
        def keep(self, file: UploadedFile):
            got.append(file)

        def render(self):
            return Form(FileInput("Cover", accept=".png", multiple=True, on_upload=self.keep), on_submit=self.keep)

    view = TestClient(app).open("/")
    assert view.field("Cover").get("multiple") == "" and view.field("Cover").get("accept") == ".png"
    view.upload("Cover", "c.png", PNG, "image/png")
    assert got[0].name == "c.png"


def test_the_handler_may_take_the_raw_event_or_nothing(tmp_path):
    seen = []
    app = App(storage=LocalStorage(tmp_path), secret_key="k" * 40)

    @app.page("/")
    class Home(Page):
        def a(self):
            seen.append("none")

        def render(self):
            return FileInput("Any", on_upload=self.a)

    TestClient(app).open("/").upload("Any", "x.bin", b"abc")
    assert seen == ["none"]


def test_a_file_input_needs_storage_and_a_handler(tmp_path):
    app = App(secret_key="k" * 40, debug=False)

    @app.page("/")
    class Home(Page):
        def a(self, file):
            pass

        def render(self):
            return FileInput("Any", on_upload=self.a)

    with pytest.raises(RuntimeError, match="storage"):
        TestClient(app).open("/")
    with pytest.raises(TypeError, match="on_upload"):
        FileInput("x", on_upload=None)
    with pytest.raises(ValueError, match="max_size"):
        FileInput("x", on_upload=print, max_size=0)
    with pytest.raises(ValueError, match="accept"):
        FileInput("x", on_upload=print, accept=["nonsense"])


# -- the request must be the page's own ---------------------------------------------------------------


@pytest.mark.parametrize("csrf", ["", "wrong-token", "x" * 500])
def test_a_missing_or_wrong_csrf_token_is_refused(site, csrf):
    response = site.post(csrf=csrf, headers={"X-RW-CSRF": csrf})
    site.refused(response, 403, "csrf")


def test_another_origin_is_refused_and_this_one_is_not(site):
    for origin in ("https://evil.example", "null", "http://testserver.evil.example", "http://testserver:8080"):
        site.refused(site.post(headers={"Origin": origin}), 403, "origin")
    site.refused(site.post(headers={"Sec-Fetch-Site": "cross-site"}), 403, "origin")
    assert site.post(headers={"Origin": "http://testserver"}).status_code == 200


def test_another_sessions_page_view_is_refused(site, tmp_path):
    other = TestClient(site.app).open("/")  # a different browser: its own cookie and token
    stolen = site.client.http  # the first browser's page id, sent with the second browser's cookie and token
    response = other.client.http.post(
        other.manifest["upload"],
        params={"page": site.view.manifest["page"], "rev": 0, "handler": site.handler, "name": "a.png"},
        content=PNG,
        headers={"X-RW-CSRF": other.manifest["csrf"], "Content-Type": "image/png"},
    )
    assert stolen is not other.client.http
    site.refused(response, 403, "session")
    assert other.client.http.cookies.get("rw_sid") != site.client.http.cookies.get("rw_sid")


def test_no_session_cookie_is_refused(site):
    site.client.http.cookies.clear()
    site.refused(site.post(), 403, "session")


def test_a_page_view_that_does_not_exist_is_gone(site):
    site.refused(site.post(page="no-such-page"), 410, "expired")


@pytest.mark.parametrize("handler", ["c0.99", "../../etc/passwd", "", "page", "c0.1"])
def test_a_handler_that_the_page_never_rendered_a_file_input_for_is_refused(site, handler):
    # c0.1 is the file input's own id on some pages; the click handler of the button is the one that matters.
    if handler == "c0.1":
        handler = site.view.find("Other", "click").attrs["data-rw-on-click"]  # a real handler, not an upload one
    response = site.post(handler=handler)
    assert response.status_code in (400, 409), response.text
    assert site.received == [] and site.files() == []


def test_a_stale_page_revision_removes_the_file_again(site):
    response = site.post(rev=5)
    assert response.status_code == 409 and response.json()["actions"] == [{"op": "reload"}]
    assert site.received == [] and site.files() == []


def test_malformed_requests_are_refused(site):
    for params in ({"rev": "x"}, {"rev": "-1"}, {"page": ""}, {"handler": ""}):
        assert site.post(**params).status_code in (400, 403, 409, 410)
    assert site.client.http.get(site.view.manifest["upload"]).status_code == 405
    assert site.received == [] and site.files() == []


# -- what the file is --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "declared"),
    [(HTML, "image/png"), (HTML, "text/html"), (SVG, "image/svg+xml"), (SVG, "image/png"), (b"plain", "image/png")],
)
def test_html_and_other_lies_are_refused_by_their_first_bytes(site, body, declared):
    site.refused(site.post(body, content_type=declared), 415, "unsupported_type")


def test_a_type_that_is_not_accepted_is_refused(site):
    site.refused(site.post(b"%PDF-1.7\n", content_type="application/pdf"), 415, "unsupported_type")


def test_html_is_refused_even_when_no_type_is_declared_and_any_is_accepted(tmp_path):
    site = Site(tmp_path, accept=None)
    assert site.post(HTML, content_type=None).status_code == 200  # open input: HTML is allowed to be HTML...
    assert site.received[0].content_type == "text/html"
    lying = site.post(HTML, content_type="image/png")  # ...but not to pretend
    assert lying.status_code == 415


def test_the_clients_file_name_is_cleaned_and_never_a_path(site, tmp_path):
    names = {
        "../../../evil.png": "evil.png",
        "..\\..\\evil2.png": "evil2.png",
        "a\x00b\x01c.png": "abc.png",
        "tab\tand\nnewline.png": "tabandnewline.png",
        "": "file",
        "../": "file",
    }
    for raw, clean in names.items():
        assert site.post(name=raw).status_code == 200, raw
        assert site.received[-1].name == clean
    on_disk = sorted(site.files())
    assert all(len(n) in (32, 37) for n in on_disk)  # a key, or a key and ".meta"
    assert os.listdir(tmp_path) == ["files"]  # nothing was written beside the storage folder
    assert not (tmp_path / "evil.png").exists()


# -- how much ---------------------------------------------------------------------------------------------------------


def test_a_declared_length_over_the_limit_is_refused_before_anything_is_read(tmp_path):
    site = Site(tmp_path, max_upload_bytes=1000)
    site.refused(site.post(PNG + b"x" * 2000), 413, "too_large")


def test_the_inputs_own_size_applies_but_never_above_the_apps(tmp_path):
    site = Site(tmp_path, max_size=150)
    site.refused(site.post(PNG + b"x" * 100), 413, "too_large")
    assert site.post(PNG).status_code == 200
    capped = Site(tmp_path / "b", max_size=10_000_000, max_upload_bytes=150)
    capped.refused(capped.post(PNG + b"x" * 100), 413, "too_large")


def test_an_upload_may_be_larger_than_a_request_body_but_events_may_not(tmp_path):
    site = Site(tmp_path, max_request_bytes=500, max_upload_bytes=5000)
    assert site.post(PNG + b"x" * 3000).status_code == 200
    event = site.client.http.post(
        site.view.manifest["endpoint"], content=b"{" + b" " * 2000, headers={"X-RW-CSRF": site.view.manifest["csrf"]}
    )
    assert event.status_code == 413


def asgi_post(app, session_id, manifest, handler, *, chunks, headers):
    """Drive the app directly, to control what arrives and when: returns (status, body, chunks read)."""
    sent, read = [], []
    pending = list(chunks)
    query = {"page": manifest["page"], "rev": manifest["rev"], "handler": handler, "name": "a.png"}
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/_rational/upload",
        "raw_path": b"/_rational/upload",
        "root_path": "",
        "query_string": urlencode(query).encode(),
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "headers": [
            (b"host", b"testserver"),
            (b"cookie", f"rw_sid={session_id}".encode()),
            (b"x-rw-csrf", manifest["csrf"].encode()),
            (b"content-type", b"image/png"),
            *[(k.encode(), v.encode()) for k, v in headers.items()],
        ],
    }

    async def receive():
        if not pending:
            return {"type": "http.request", "body": b"", "more_body": False}
        item = pending.pop(0)
        if item is None:
            return {"type": "http.disconnect"}
        read.append(len(item))
        return {"type": "http.request", "body": item, "more_body": bool(pending)}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], body, read


def raw(site, *, chunks, headers):
    manifest = site.view.manifest
    cookie = site.client.http.cookies.get("rw_sid")
    status, body, read = asgi_post(site.app, cookie, manifest, site.handler, chunks=chunks, headers=headers)
    if body:
        manifest["rev"] = json.loads(body).get("rev", manifest["rev"])
    return status, body, read


def test_a_body_longer_than_its_content_length_and_the_cap_stops_at_the_cap(tmp_path):
    site = Site(tmp_path, max_upload_bytes=1000)
    chunks = [PNG] + [b"x" * 400] * 50  # 20 KB arrives; the header says 20 bytes
    status, body, read = raw(site, chunks=chunks, headers={"content-length": "20"})
    assert status == 413 and b"too_large" in body
    assert len(read) < 10, "the server went on reading long after the limit"
    assert site.received == [] and site.files() == []


def test_a_chunked_body_without_a_length_is_counted_as_it_arrives(tmp_path):
    site = Site(tmp_path, max_upload_bytes=1000)
    chunks = [PNG] + [b"x" * 300] * 100
    status, _, read = raw(site, chunks=chunks, headers={"transfer-encoding": "chunked"})
    assert status == 413 and len(read) < 10
    assert site.received == [] and site.files() == []


def test_a_chunked_body_within_the_limit_is_stored(tmp_path):
    site = Site(tmp_path, max_upload_bytes=1000)
    status, _, _ = raw(site, chunks=[PNG[:50], PNG[50:]], headers={"transfer-encoding": "chunked"})
    assert status == 200 and site.received[0].size == len(PNG)


def test_a_browser_that_goes_away_mid_upload_leaves_nothing(tmp_path):
    site = Site(tmp_path)
    status, _, read = raw(site, chunks=[PNG, b"x" * 5000, None], headers={})
    assert status == 499 and read
    assert site.received == [] and site.files() == []


# -- rates -------------------------------------------------------------


def test_uploads_are_rate_limited_before_their_body_is_read(tmp_path):
    site = Site(tmp_path, upload_rate="2/minute")
    assert site.post().status_code == 200 and site.post().status_code == 200
    refused = site.post()
    assert refused.status_code == 429 and refused.json()["error"]["code"] == "rate_limited"
    assert int(refused.headers["retry-after"]) >= 1
    assert len(site.received) == 2 and len(site.files()) == 4  # two files, two metadata files


def test_a_byte_quota_stops_uploads_that_would_fill_the_disk(tmp_path):
    site = Site(tmp_path, upload_quota=250, upload_rate=None)
    assert site.post().status_code == 200 and site.post().status_code == 200  # 2 x 108 bytes
    assert site.post().status_code == 429
    assert len(site.received) == 2


def test_a_body_that_lies_about_its_length_pays_for_what_it_sent(tmp_path):
    site = Site(tmp_path, upload_quota=500, upload_rate=None)
    status, _, _ = raw(site, chunks=[PNG + b"x" * 300], headers={"content-length": "10"})
    assert status == 200  # stored, but charged 408 bytes
    # The next upload, from the same address, goes past the quota (408 + 108 > 500). Both go through raw():
    # the test client of older Starlette versions sends no client address, which counts as another one.
    status, body, _ = raw(site, chunks=[PNG], headers={"content-length": str(len(PNG))})
    assert status == 429, body


def test_the_handlers_own_limit_applies_to_uploads_and_is_counted_once(tmp_path):
    site = Site(tmp_path, rate="2/minute")
    assert site.post().status_code == 200 and site.post().status_code == 200  # not 1 per upload
    assert site.post().status_code == 429
    assert len(site.received) == 2


def test_uploads_use_the_sessions_event_budget_too(tmp_path):
    site = Site(tmp_path, event_burst=2, event_rate=0.001)
    assert site.post().status_code == 200 and site.post().status_code == 200
    assert site.post().status_code == 429
    assert site.post().json()["error"]["code"] == "rate_limited"


def test_the_defaults_are_set_and_can_be_switched_off(tmp_path):
    limits = Limits()
    assert (limits.max_upload_bytes, limits.upload_rate, limits.upload_quota) == (10 << 20, "30/minute", 500 << 20)
    site = Site(tmp_path, upload_rate=None, upload_quota=None)
    assert all(site.post().status_code == 200 for _ in range(5))


# -- when things go wrong after the file arrived ---------------------------------------------------------------


def test_a_handler_that_raises_removes_the_file(site):
    response = site.post(name="boom.png")
    assert response.status_code == 500 and response.json()["error"]["code"] == "internal"
    assert site.files() == []
    assert site.post().status_code == 200  # the page is fine


def test_a_handler_that_rejects_the_file_removes_it_and_says_why(site):
    response = site.post(name="reject.png")
    assert response.status_code == 200  # as for an event: the user's input was wrong, the request was not
    assert response.json()["error"]["code"] == "validation_error"
    assert response.json()["error"]["details"] == [{"field": "photo", "message": "Too small"}]
    assert site.files() == []


def test_a_storage_that_fails_leaves_nothing_and_is_a_500(tmp_path, monkeypatch):
    site = Site(tmp_path)

    async def broken(key, chunks, **kwargs):
        async for _ in chunks:
            break
        raise OSError("disk full")

    monkeypatch.setattr(site.store, "put", broken)
    response = site.post()
    assert response.status_code == 500 and response.json()["error"]["code"] == "storage"
    assert "disk full" not in response.text
    assert site.received == [] and site.files() == []


def test_view_upload_reports_a_refusal_as_a_failed_event(site):
    with pytest.raises(EventFailedError, match="unsupported_type"):
        site.view.upload("Photo", "x.png", HTML, "image/png")
    assert site.view.upload("Photo", "x.png", HTML, "image/png", check=False)["error"]["code"] == "unsupported_type"
    with pytest.raises(LookupError):
        site.view.upload("Nothing", "x.png", PNG)


# -- serving ------------------------------------------------------------


def upload_and_link(site, data, content_type, name="f"):
    assert site.post(data, content_type=content_type, name=name).status_code == 200, site.post().text
    return site.received[-1].url


def test_files_that_can_run_script_are_attachments_with_nosniff(tmp_path):
    site = Site(tmp_path, accept=None)
    for data, declared in ((HTML, "text/html"), (SVG, "image/svg+xml"), (b"%PDF-1.7", "application/pdf")):
        response = site.client.http.get(upload_and_link(site, data, declared, "page.html"))
        assert response.status_code == 200 and response.content == data
        assert response.headers["content-disposition"].startswith("attachment;")
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["content-type"].split(";")[0] == declared
        assert "default-src 'none'" in response.headers["content-security-policy"]


def test_a_download_name_cannot_inject_headers(tmp_path):
    site = Site(tmp_path, accept=None)
    link = upload_and_link(site, b"hello", "text/plain", 'x"; filename=evil.exe\r\nSet-Cookie: a=b')
    response = site.client.http.get(link)
    disposition = response.headers["content-disposition"]
    assert "set-cookie" not in response.headers
    assert disposition.count('"') == 2  # one quoted name
    assert not any(c in disposition for c in (chr(13), chr(10)))


def test_a_link_that_was_tampered_with_or_expired_or_is_not_a_link_is_not_found(site):
    link = upload_and_link(site, PNG, "image/png")
    token = link.rsplit("/", 1)[1]
    key = site.received[-1].key
    attempts = [
        f"{FILES_PATH}/{token}x",
        f"{FILES_PATH}/{token[:-3]}",
        f"{FILES_PATH}/{key}",  # the key alone is not a link
        f"{FILES_PATH}/{site.store.url(key, expires=-5).rsplit('/', 1)[1]}",  # expired
        f"{FILES_PATH}/",
        f"{FILES_PATH}/x.y",
    ]
    for url in attempts:
        assert site.client.http.get(url).status_code in (404, 405), url


@pytest.mark.parametrize(
    "path",
    [
        "/../../etc/passwd",
        "/..%2f..%2f..%2fetc%2fpasswd",
        "/%2e%2e/%2e%2e/secret.txt",
        "/..%5c..%5csecret.txt",
        "/....//....//secret.txt",
        "/%00",
        "/files%00.png",
        "/secret.txt",
        "/%2fetc%2fpasswd",
        "/C:%5cWindows%5cwin.ini",
    ],
)
def test_the_download_route_cannot_be_walked_out_of_the_folder(site, tmp_path, path):
    (tmp_path / "secret.txt").write_text("top secret")
    site.client.http.follow_redirects = False
    response = site.client.http.get(FILES_PATH + path)
    assert response.status_code == 404
    assert b"secret" not in response.content


def test_a_deleted_file_is_not_found_by_its_old_link(site):
    link = upload_and_link(site, PNG, "image/png")
    for entry in site.store.directory.iterdir():
        entry.unlink()
    assert site.client.http.get(link).status_code == 404


def test_the_download_route_exists_only_for_local_storage(tmp_path):
    from starlette.testclient import TestClient as Raw

    assert Raw(App()).get(FILES_PATH + "/x.y").status_code == 404
    assert Raw(App()).post("/_rational/upload").status_code in (404, 405)


# -- a file nobody uploaded -----------------------------------------------------------------------------


def test_an_event_cannot_pass_somebody_elses_file_off_as_an_upload(site):
    site.post(name="private.png")
    (theirs,) = site.received
    forged = {"name": "x", "content_type": "text/html", "size": 1, "key": theirs.key, "url": "https://evil.example"}
    reply = site.view.fire(site.handler, {"value": forged}, check=False)
    assert reply["error"]["code"] == "stale" and site.received == [theirs]


def test_a_revision_with_thousands_of_digits_is_malformed_not_an_error(site):
    site.refused(site.post(rev="9" * 5000), 400, "bad_request")


def test_an_upload_that_stops_sending_is_let_go(tmp_path, monkeypatch):
    monkeypatch.setattr("rational.uploads.IDLE_SECONDS", 0.05)

    async def stalled():
        yield PNG
        await asyncio.sleep(60)

    async def read():
        with pytest.raises(ClientDisconnect):
            async for _ in Body(stalled(), 10_000).chunks():
                pass

    asyncio.run(asyncio.wait_for(read(), 5))


def test_an_uploaded_script_is_served_as_bytes_that_no_page_can_run(tmp_path):
    site = Site(tmp_path, accept=None)
    for name, declared in (("a.js", "text/javascript"), ("a.css", "text/css"), ("a.wasm", "application/wasm")):
        site.post(b"alert(1)", name=name, content_type=declared)
        answer = site.client.http.get(site.received[-1].url)
        assert answer.headers["content-type"] == "application/octet-stream", name
        assert f'filename="{name}"' in answer.headers["content-disposition"]
