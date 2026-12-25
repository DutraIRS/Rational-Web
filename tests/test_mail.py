"""Email: components rendered for mail clients, backends, background delivery, and the HTTP helper."""

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from pydantic import ValidationError

from rational import App, Button, ButtonLink, Column, Component, Heading, Link, Row, Style, Text, _http, h
from rational._maillayout import for_mail
from rational.jobs import Jobs
from rational.mail import SMTP, Console, Email, Mailer, Memory, Postmark, Resend, html_to_text, render_email
from rational.rendering.nodes import Node


class Welcome(Component):
    name: str

    def render(self):
        return Column(
            Heading(f"Welcome, {self.name}"),
            Text("Thanks for joining."),
            Link("Open the app", href="https://shop.example/app"),
            gap="md",
        )


async def test_components_become_emails_with_inline_styles_and_a_text_version():
    outbox = Memory()
    mailer = Mailer(App(), outbox, sender="Shop <hi@shop.example>")
    await mailer.send("ada@example.com", "Welcome", Welcome(name="Ada"), bcc=["log@shop.example"])
    email = outbox.outbox[0]
    assert email.to == ["ada@example.com"] and email.sender == "Shop <hi@shop.example>"
    assert "<title>Welcome</title>" in email.html and "Welcome, Ada" in email.html
    assert "flex" not in email.html and "gap:" not in email.html
    assert "color:#" in email.html  # theme colors filled in: mail clients ignore CSS variables
    assert "var(" not in email.html and 'class="rw-' not in email.html and "data-rw" not in email.html
    assert "&quot;Segoe UI&quot;" in email.html  # quotes in token values stay inside the attribute
    assert email.text == "Welcome, Ada\n\nThanks for joining.\n\nOpen the app (https://shop.example/app)\n"


def test_messages_have_both_versions_and_no_header_injection():
    email = Email(sender="a@x.example", to=["b@x.example"], subject="Hi", html="<p>Hi</p>", text="Hi", bcc=["c@x"])
    msg = email.message()
    assert msg.is_multipart() and [p.get_content_type() for p in msg.iter_parts()] == ["text/plain", "text/html"]
    assert msg["Bcc"] is None and msg["Message-ID"].endswith("@x.example>")  # no Bcc header; id from the sender
    for field in ({"subject": "Hi\nBcc: everyone@x"}, {"to": ["b@x\r\nBcc: e@x"]}, {"reply_to": "r@x\n"}):
        with pytest.raises(ValidationError, match="single line"):
            Email(**{**email.model_dump(), **field})


def test_html_to_text_keeps_paragraphs_lists_and_links():
    html = "<html><head><style>p{}</style></head><body><h1>Title</h1><p>One &amp; two</p>"
    html += '<ul><li>A</li><li>B</li></ul><a href="https://x.example">Go</a><a href="#top">Top</a></body></html>'
    assert html_to_text(html) == "Title\n\nOne & two\n\n- A\n- B\n\nGo (https://x.example)Top\n"


async def test_background_delivery_goes_through_jobs():
    outbox, jobs = Memory(), Jobs()
    mailer = Mailer(App(), outbox, sender="hi@shop.example", jobs=jobs)
    await mailer.send(["a@x.example", "b@x.example"], "Raw", "<p>Trusted <b>HTML</b></p>", text="Plain")
    assert outbox.outbox == []  # queued, not sent yet
    assert await jobs.run_pending() == 1
    assert outbox.outbox[0].html == "<p>Trusted <b>HTML</b></p>" and outbox.outbox[0].text == "Plain"


async def test_api_backends_send_json(monkeypatch):
    calls = []

    async def fake_request(method, url, **kwargs):
        calls.append((url, kwargs["json_body"], kwargs["headers"]))

    monkeypatch.setattr(_http, "request", fake_request)
    email = Email(sender="a@x", to=["b@x"], subject="S", html="<p>H</p>", text="H", cc=["c@x"], reply_to="r@x")
    await Resend("re_key").send(email)
    await Postmark("pm_token").send(email.model_copy(update={"bcc": ["d@x"]}))
    (resend_url, resend, resend_headers), (pm_url, pm, pm_headers) = calls
    assert resend_url == "https://api.resend.com/emails" and resend_headers["Authorization"] == "Bearer re_key"
    assert resend["to"] == ["b@x"] and resend["reply_to"] == "r@x" and resend["text"] == "H"
    assert pm_url == "https://api.postmarkapp.com/email" and pm_headers["X-Postmark-Server-Token"] == "pm_token"
    assert pm["To"] == "b@x" and pm["Cc"] == "c@x" and pm["Bcc"] == "d@x" and pm["ReplyTo"] == "r@x"


async def test_smtp_uses_starttls_login_and_every_recipient(monkeypatch):
    sessions = []

    class FakeSMTP:
        def __init__(self, host, port, timeout, **kwargs):
            sessions.append(self)
            self.address, self.steps = (host, port), []

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.steps.append("quit")

        def starttls(self, context):
            self.steps.append("starttls")

        def login(self, user, password):
            self.steps.append(("login", user, password))

        def send_message(self, msg, to_addrs):
            self.steps.append(("send", msg["Subject"], to_addrs))

    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("smtplib.SMTP_SSL", FakeSMTP)
    email = Email(sender="a@x", to=["b@x"], subject="S", html="<p>H</p>", text="H", cc=["c@x"], bcc=["d@x"])
    await SMTP("smtp.example", username="u", password="p").send(email)
    await SMTP("smtp.example", security="tls").send(email)
    first, second = sessions
    assert first.address == ("smtp.example", 587) and second.address == ("smtp.example", 465)
    assert first.steps == ["starttls", ("login", "u", "p"), ("send", "S", ["b@x", "c@x", "d@x"]), "quit"]
    assert second.steps == [("send", "S", ["b@x", "c@x", "d@x"]), "quit"]
    with pytest.raises(ValueError, match="security"):
        SMTP("x", security="ssl")  # type: ignore[arg-type]


async def test_console_logs_messages(caplog):
    with caplog.at_level(logging.WARNING, "rational.mail"):
        await Console().send(Email(sender="a@x", to=["b@x"], subject="Hello", html="", text="Body"))
    assert "email to b@x: Hello" in caplog.text and "Body" in caplog.text


@pytest.fixture
def local_server():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            body = self.rfile.read(length).decode()
            if self.path == "/fail":
                self.send_response(422)
                self.end_headers()
                self.wfile.write(b'{"error":"nope"}')
                return
            if self.path == "/html":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"<html>an error page, with status 200</html>")
                return
            if self.path == "/moved":
                self.send_response(302)
                self.send_header("Location", "https://evil.example/")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            echo = {"body": body, "type": self.headers["Content-Type"], "auth": self.headers.get("Authorization")}
            self.wfile.write(json.dumps(echo).encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


async def test_http_helper_sends_json_and_forms_and_reports_errors(local_server):
    echo = await _http.request("POST", local_server + "/", json_body={"a": 1}, auth=("user", "pw"))
    assert json.loads(echo["body"]) == {"a": 1} and echo["type"] == "application/json"
    assert echo["auth"] == "Basic dXNlcjpwdw=="
    echo = await _http.request("POST", local_server + "/", form={"b": "2 3"})
    assert echo["body"] == "b=2+3" and echo["type"] == "application/x-www-form-urlencoded"
    with pytest.raises(_http.HTTPError) as failed:
        await _http.request("POST", local_server + "/fail", json_body={})
    assert failed.value.status == 422 and "nope" in failed.value.body
    with pytest.raises(_http.HTTPError) as moved:  # redirects are not followed
        await _http.request("POST", local_server + "/moved", json_body={})
    assert moved.value.status == 302
    with pytest.raises(_http.HTTPError) as unreachable:
        await _http.request("POST", "http://127.0.0.1:9/", json_body={}, timeout=2)
    assert unreachable.value.status == 0
    with pytest.raises(ValueError, match="plain HTTP"):
        await _http.request("POST", "http://api.example/", json_body={})


def test_html_to_text_decodes_once_and_keeps_text_at_the_end():
    assert html_to_text("<p>Tom &amp;amp; Jerry &lt;b&gt;</p>") == "Tom &amp; Jerry <b>\n"
    assert html_to_text("no tags, and a trailing &amp") == "no tags, and a trailing &\n"


async def test_smtp_names_itself_after_the_sender_without_asking_dns(monkeypatch):
    names = []

    class FakeSMTP:
        def __init__(self, host, port, local_hostname=None, timeout=None, **kwargs):
            names.append(local_hostname)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def starttls(self, context):
            pass

        def send_message(self, msg, to_addrs):
            pass

    monkeypatch.setattr("smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("smtplib.SMTP_SSL", FakeSMTP)
    email = Email(sender="Shop <hi@shop.example>", to=["b@x"], subject="S", html="<p>H</p>", text="H")
    await SMTP("smtp.example").send(email)
    await SMTP("smtp.example", security="tls").send(email)
    assert names == ["shop.example", "shop.example"]


async def test_resend_leaves_out_empty_recipients(monkeypatch):
    sent = []

    async def fake(method, url, *, json_body=None, **kwargs):
        sent.append(json_body)

    monkeypatch.setattr(_http, "request", fake)
    await Resend("key").send(Email(sender="a@x", to=["b@x"], subject="S", html="<p>H</p>", text="H"))
    await Resend("key").send(Email(sender="a@x", to=["b@x"], subject="S", html="H", text="H", cc=["c@x"], bcc=["d@x"]))
    assert "cc" not in sent[0] and "bcc" not in sent[0]
    assert sent[1]["cc"] == ["c@x"] and sent[1]["bcc"] == ["d@x"]


async def test_emails_hold_no_runtime_markers_and_their_components_unmount():
    unmounted = []

    class Tracked(Component):
        def unmount(self):
            unmounted.append(True)

        def render(self):
            return Button("Hi", on_click=lambda: None)

    html = await render_email(App(), Tracked(), "Subject")
    assert "data-rw" not in html and unmounted == [True]


async def test_http_helper_reports_nonsense_and_huge_answers(local_server, monkeypatch):
    with pytest.raises(_http.HTTPError) as nonsense:
        await _http.request("POST", local_server + "/html", json_body={})
    assert nonsense.value.status == 200 and "<html" in nonsense.value.body
    monkeypatch.setattr(_http, "MAX_ANSWER_BYTES", 4)
    with pytest.raises(_http.HTTPError, match="too large"):
        await _http.request("POST", local_server + "/", json_body={})


def test_smtp_refuses_a_password_without_encryption_except_on_this_machine():
    with pytest.raises(ValueError, match="clear text"):
        SMTP("smtp.example.com", username="ada", password="pw", security="none")
    SMTP("localhost", username="ada", password="pw", security="none")  # a local relay: nothing crosses the network
    SMTP("smtp.example.com", security="none")  # no credentials to leak


async def test_a_message_carries_custom_headers_and_an_unsubscribe():
    outbox = Memory()
    mailer = Mailer(App(), outbox, sender="Shop <hi@shop.example>")
    await mailer.send(
        "ada@example.com",
        "Digest",
        Text("Today"),
        headers={"List-Unsubscribe": "<https://shop.example/unsub>"},
        unsubscribe="https://shop.example/unsub-2",
    )
    email = outbox.outbox[0]
    # the shortcut wins for its two headers, and writes both of RFC 8058
    assert email.headers["List-Unsubscribe"] == "<https://shop.example/unsub-2>"
    assert email.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    msg = email.message()  # the headers reach the SMTP message too
    assert msg["List-Unsubscribe"] == "<https://shop.example/unsub-2>"
    assert msg["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"


def test_custom_headers_are_checked_like_every_other_header():
    base = dict(sender="a@x.example", to=["b@x.example"], subject="Hi", html="<p>Hi</p>", text="Hi")
    with pytest.raises(ValidationError, match="single line"):
        Email(**base, headers={"X-Extra": "one\ntwo"})
    with pytest.raises(ValidationError, match="not a valid header name"):
        Email(**base, headers={"X Extra": "v"})
    with pytest.raises(ValidationError, match="writes this header itself"):
        Email(**base, headers={"Subject": "mine"})


async def test_the_api_backends_carry_custom_headers(monkeypatch):
    calls = []

    async def fake_request(method, url, **kwargs):
        calls.append(kwargs["json_body"])

    monkeypatch.setattr(_http, "request", fake_request)
    email = Email(sender="a@x", to=["b@x"], subject="S", html="", text="", headers={"List-Unsubscribe": "<https://x>"})
    await Resend("k").send(email)
    await Postmark("t").send(email)
    assert calls[0]["headers"] == {"List-Unsubscribe": "<https://x>"}  # Resend: an object
    assert calls[1]["Headers"] == [{"Name": "List-Unsubscribe", "Value": "<https://x>"}]  # Postmark: a list


async def html_of(body):
    return (await render_email(App(), body, "s")).partition("<body")[2].partition(">")[2].removesuffix("</body></html>")


async def test_a_column_is_stacked_without_flexbox():
    """Gmail keeps display:flex and drops flex-direction: every message of Accounts came out as one row (#64)."""
    html = await html_of(
        Column(Text("One"), Link("Two", href="https://x.example"), "Three", gap="16px", align="center")
    )
    assert "flex" not in html and "gap" not in html
    assert html.startswith('<div style="text-align:center;"><div><p style="margin:0;">One</p></div>')
    assert html.count('<div style="margin-top:16px;">') == 2 and html.endswith(">Three</div></div>")


async def test_a_row_is_a_table_with_one_line():
    html = await html_of(Row("Total", Text("$5"), justify="between", gap="8px"))
    assert "flex" not in html and html.count("<tr>") == 1 and html.count("<td") == 2 and 'role="presentation"' in html
    assert 'style="width:100%;"' in html and "padding:0 0 0 8px;vertical-align:middle;text-align:right;" in html
    assert html_to_text("<table><tr><td>Total</td><td>$5</td></tr></table>") == "Total $5\n"


async def test_a_row_that_wraps_can_still_wrap():
    html = await html_of(Row("a", "b", wrap=True, gap="8px"))
    assert "<table" not in html and html.count("display:inline-block;vertical-align:middle;margin:0 8px 8px 0;") == 2


async def test_a_button_keeps_its_padding_and_stays_as_wide_as_its_text():
    html = await html_of(ButtonLink("Go", href="https://x.example"))
    assert "display:inline-block;" in html and "padding-left:18px;padding-right:18px;padding-top:10px;" in html
    assert "padding-inline" not in html and "padding-block" not in html


async def test_a_list_stays_a_list_and_semicolons_in_a_url_do_not_end_a_declaration():
    items = h("ul", h("li", "a"), h("li", "b", style=Style(color="red")), style=Style(layout="vertical", gap="4px"))
    html = await html_of(items)
    assert html == '<ul><li>a</li><li style="color:red;margin-top:4px;">b</li></ul>'
    picture = 'background:url(data:image/png;base64,AA==);font-family:"a;b";padding-inline:1px 2px'
    done = for_mail(Node("p", (("style", picture),), ()))
    assert done.attr("style") == (
        'background:url(data:image/png;base64,AA==);font-family:"a;b";padding-left:1px;padding-right:2px;'
    )
