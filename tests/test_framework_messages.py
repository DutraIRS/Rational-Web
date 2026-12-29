"""The framework's own messages for visitors: one key each, English by default, translated by the app's I18n."""

import ast
import copy
import pickle
import re
import string
from datetime import date
from pathlib import Path
from typing import Annotated

import pytest
from pydantic import BaseModel, Field
from starlette.testclient import TestClient as StarletteClient

from rational import (
    App,
    Button,
    Column,
    Combobox,
    DataGrid,
    DatePicker,
    FieldError,
    Form,
    GridColumn,
    I18n,
    Input,
    Limits,
    Modal,
    ModelForm,
    Page,
    RadioGroup,
    Socket,
    Suspense,
    Text,
    Toast,
)
from rational.backend import Service, remote
from rational.bots import HumanCheck, limit
from rational.context import Context
from rational.messages import BROWSER_KEYS, MESSAGES, PREFIX, Message, browser_strings, localize, pydantic_message
from rational.oauth import OAuth, google
from rational.testing import TestClient

ROOT = Path(__file__).resolve().parent.parent
SECRET = "k" * 40
PT = {"accept-language": "pt", "accept": "text/html"}


def marked(key: str) -> str:
    """A translation that shows which key it is for, and keeps the key's parameters."""
    return f"[pt {key}]" + "".join(f" {{{name}}}" for name in params_of(MESSAGES[key]))


def params_of(template: str) -> list[str]:
    return [name for _, name, _, _ in string.Formatter().parse(template) if name]


def translated_app(catalog: dict[str, str] | None = None, **options) -> App:
    """An app whose Portuguese catalog translates every framework message (or just ``catalog``)."""
    pt = catalog if catalog is not None else {key: marked(key) for key in MESSAGES}
    return App(i18n=I18n({"en": {}, "pt": pt}), **options)


def _located(app: App, locale: str) -> Context:
    ctx = Context(app, None)
    ctx._locale = locale
    return ctx


# -- the catalog ------------------------------------------------------------------------------------


def test_every_key_is_reserved_and_has_an_english_text():
    assert MESSAGES and all(key.startswith(PREFIX) and MESSAGES[key].strip() for key in MESSAGES)
    assert all(key.count(" ") == 0 for key in MESSAGES)
    assert set(BROWSER_KEYS) == {key for key in MESSAGES if key.startswith("rw.browser.")}


@pytest.mark.parametrize("key", list(MESSAGES))
def test_every_message_is_translated_with_its_parameters(key):
    params = {name: "X" for name in params_of(MESSAGES[key])}
    if "count" in params:
        params["count"] = 7
    english = Message(key, **params)
    assert english == MESSAGES[key].format(**params) and english.key == key

    assert localize(english, _located(App(), "pt")) is english  # no I18n: unchanged, the same object
    assert localize(english, _located(translated_app({}), "pt")) is english  # a catalog without the key
    assert localize(english, None) is english

    pt = {key: f"PT {MESSAGES[key]}"}
    assert localize(english, _located(translated_app(pt), "pt")) == "PT " + english
    assert localize(english, _located(translated_app(pt), "en")) == english  # the visitor's language has no catalog


def test_messages_work_inside_dicts_and_lists_and_survive_copying():
    ctx = _located(translated_app({"rw.error.forbidden": "Negado"}), "pt")
    payload = {
        "error": {"message": Message("rw.error.forbidden"), "details": [{"message": Message("rw.error.forbidden")}]}
    }
    assert localize(payload, ctx) == {"error": {"message": "Negado", "details": [{"message": "Negado"}]}}
    english = Message("rw.error.forbidden")
    assert type(copy.copy(english)) is str and pickle.loads(pickle.dumps(english)) == "Not allowed"
    with pytest.raises(KeyError):
        Message("rw.no.such.key")


def test_plural_forms_follow_count():
    ctx = _located(
        translated_app({"rw.rate_limit.retry.one": "em {count} segundo", "rw.rate_limit.retry.other": "em {count} s"}),
        "pt",
    )
    assert localize(Message("rw.rate_limit.retry", count=1), ctx) == "em 1 segundo"
    assert localize(Message("rw.rate_limit.retry", count=30), ctx) == "em 30 s"


# -- pages and error responses -------------------------------------------------------------------------


def make_app(**options) -> App:
    app = translated_app(**options)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Text("home")

    @app.page("/limited")
    @limit("1/minute")
    class Limited(Page):
        def render(self):
            return Text("ok")

    @app.page("/private", auth="required")
    class Private(Page):
        def render(self):
            return Text("secret")

    return app


def test_the_404_page_follows_the_visitors_language():
    with TestClient(make_app()) as client:
        res = client.http.get("/missing", headers=PT)
        assert res.status_code == 404
        assert "[pt rw.page.not_found]" in res.text and "[pt rw.page.home_link]" in res.text and 'lang="pt"' in res.text
        res = client.http.get("/missing", headers={"accept": "text/html"})
        assert "Page not found" in res.text and "Go to the home page" in res.text and 'lang="en"' in res.text
        assert (
            client.http.get("/missing", headers={"accept-language": "pt"}).json()["detail"] == "Not Found"
        )  # not HTML


def test_sign_in_required_and_rate_limit_pages():
    with TestClient(make_app()) as client:
        assert "[pt rw.page.sign_in_required]" in client.http.get("/private", headers=PT).text
        client.http.get("/limited", headers=PT)
        res = client.http.get("/limited", headers=PT)
        assert res.status_code == 429
        assert re.search(r"\[pt rw\.rate_limit\.retry\] \d+", res.text)  # the count is filled in
        assert res.headers["retry-after"].isdigit()


def test_an_app_without_i18n_shows_the_english_texts_as_before():
    app = App()

    @app.page("/limited")
    @limit("1/minute")
    class Limited(Page):
        def render(self):
            return Text("ok")

    with TestClient(app) as client:
        assert "Page not found" in client.http.get("/missing", headers=PT).text
        client.http.get("/limited", headers=PT)
        assert re.search(r"Too many requests; try again in \d+ s", client.http.get("/limited", headers=PT).text)


def test_a_catalog_without_the_key_keeps_the_english_text():
    app = translated_app({"rw.page.not_found": "Não encontrada"})
    with TestClient(app) as client:
        res = client.http.get("/missing", headers=PT)
        assert "Não encontrada" in res.text and "Go to the home page" in res.text


def test_the_developers_own_error_text_is_never_replaced():
    from rational import NotFound

    app = translated_app()

    @app.page("/user")
    class User(Page):
        def mount(self):
            raise NotFound("No such user")

        def render(self):
            return Text("")

    with TestClient(app) as client:
        res = client.http.get("/user", headers=PT)
        assert "No such user" in res.text and "rw.error.not_found" not in res.text


def test_a_default_not_found_is_translated():
    from rational import NotFound

    app = translated_app()

    @app.page("/user")
    class User(Page):
        def mount(self):
            raise NotFound

        def render(self):
            return Text("")

    with TestClient(app) as client:
        assert "[pt rw.error.not_found]" in client.http.get("/user", headers=PT).text


def test_the_sign_in_error_pages():
    app = translated_app(secret_key="k" * 40)
    OAuth(app, base_url="https://shop.example/", on_login=lambda ctx, person: None).add(
        google(client_id="cid", client_secret="s")
    )
    with TestClient(app) as client:
        res = client.http.get("/auth/nobody/login", headers=PT)
        assert res.status_code == 404 and "[pt rw.signin.unknown_provider]" in res.text


# -- events ---------------------------------------------------------------------------------------------


class Signup(BaseModel):
    name: Annotated[str, Field(min_length=3)]
    age: int
    nick: str = ""


def event_app(catalog=None) -> App:
    app = translated_app(catalog, secret_key=SECRET)

    @app.page("/")
    class Home(Page):
        def join(self, form: Signup):
            if form.nick == "taken":
                raise FieldError("nick", "Taken already")
            if form.nick == "boom":
                raise RuntimeError("secret internals")

        def render(self):
            return Form(
                Input("Name", name="name"),
                Button("Join", type="submit"),
                ModelForm(Signup),
                Modal(id="dialog", title="Title"),
                Toast("Saved"),
                HumanCheck(),
                on_submit=self.join,
            )

    return app


def submit(page, **form):
    return page.submit({"name": "Ada", "age": "30", **form}, check=False)


def test_the_validation_summary_and_pydantic_messages_follow_the_visitors_language():
    catalog = {
        "rw.validation.summary": "Corrija os campos",
        "rw.pydantic.string_too_short.one": "Use ao menos {min_length} letra",
        "rw.pydantic.string_too_short.other": "Use ao menos {min_length} letras",
        "rw.pydantic.int_parsing": "Digite um número inteiro",
    }
    with TestClient(event_app(catalog)) as client:
        client.http.headers["accept-language"] = "pt"
        page = client.open("/")
        data = submit(page, name="ab", age="x")
        error = data["error"]
        assert error["code"] == "validation_error" and error["message"] == "Corrija os campos"
        assert {d["field"]: d["message"] for d in error["details"]} == {
            "name": "Use ao menos 3 letras",
            "age": "Digite um número inteiro",
        }
        assert submit(page, name="a" * 1)["error"]["details"][0]["message"] == "Use ao menos 3 letras"
        assert "input" not in str(error)  # a translation never receives what the visitor typed


def test_pydantic_messages_stay_english_without_a_translation():
    with TestClient(event_app({})) as client:
        client.http.headers["accept-language"] = "pt"
        error = submit(client.open("/"), name="ab", age="x")["error"]
        assert error["message"] == "Please correct the highlighted fields"
        messages = {d["field"]: d["message"] for d in error["details"]}
        assert messages["name"] == "String should have at least 3 characters"
        assert messages["age"].startswith("Input should be a valid integer")


def test_a_handlers_own_field_errors_are_left_alone_and_other_errors_are_translated():
    with TestClient(event_app()) as client:
        client.http.headers["accept-language"] = "pt"
        page = client.open("/")
        assert submit(page, nick="taken")["error"]["details"] == [{"field": "nick", "message": "Taken already"}]
        data = submit(page, nick="boom")
        assert data["error"] == {"code": "internal", "message": "[pt rw.error.internal]"}
        assert "secret internals" not in str(data)


def test_the_expired_page_and_session_notices():
    with TestClient(event_app()) as client:
        client.http.headers["accept-language"] = "pt"
        page = client.open("/")
        res = client.http.post(
            "/_rational/event",
            json={"v": 1, "page": "gone", "rev": 0, "handler": "x", "payload": {}},
            headers={"X-RW-CSRF": page.manifest["csrf"]},
        )
        assert res.status_code == 410 and res.json()["error"]["message"] == "[pt rw.event.expired]"
        res = client.http.post(
            "/_rational/event",
            json={"v": 9, "page": "gone", "rev": 0, "handler": "x", "payload": {}},
            headers={"X-RW-CSRF": page.manifest["csrf"]},
        )
        assert res.json()["error"]["message"] == "[pt rw.event.out_of_date]"
        res = client.http.post(
            "/_rational/event",
            json={"v": 1, "page": page.manifest["page"], "rev": 0, "handler": "x", "payload": {}},
            headers={"X-RW-CSRF": "wrong"},
        )
        assert res.json()["error"]["message"] == "[pt rw.error.csrf]"


def test_a_stale_page_and_a_burst_of_events():
    app = translated_app(limits=Limits(event_burst=2, event_rate=0.001))

    @app.page("/")
    class Home(Page):
        def render(self):
            return Button("x", on_click=lambda: None)

    with TestClient(app) as client:
        client.http.headers["accept-language"] = "pt"
        page = client.open("/")
        body = {"v": 1, "page": page.manifest["page"], "rev": 99, "handler": "x", "payload": {}}
        headers = {"X-RW-CSRF": page.manifest["csrf"]}
        res = client.http.post("/_rational/event", json=body, headers=headers)
        assert res.status_code == 409 and res.json()["error"]["message"] == "[pt rw.event.changed_elsewhere]"
        res = client.http.post("/_rational/event", json=body, headers=headers)
        res = client.http.post("/_rational/event", json=body, headers=headers)
        assert res.status_code == 429 and res.json()["error"]["message"] == "[pt rw.event.too_many]"


def test_messages_in_components_follow_the_visitors_language():
    with TestClient(event_app()) as client:
        html = client.http.get("/", headers=PT).text
        assert 'aria-label="[pt rw.dialog.close]"' in html and 'aria-label="[pt rw.toast.dismiss]"' in html
        assert "[pt rw.form.submit]" in html and "[pt rw.bot.honeypot_label]" in html
        english = client.http.get("/", headers={"accept": "text/html"}).text
        assert 'aria-label="Close"' in english and 'aria-label="Dismiss"' in english
        assert ">Submit<" in english and "Leave this empty" in english


def test_a_failed_suspense_section_says_so_in_the_visitors_language():
    app = translated_app()

    class Failed(Suspense):
        def mount(self):
            self.phase = "failed"

    @app.page("/")
    class Home(Page):
        def render(self):
            return Column(Failed(load=lambda: None))

    with TestClient(app) as client:
        assert "[pt rw.suspense.failed]" in client.http.get("/", headers=PT).text


def grids_app() -> App:
    app = translated_app()
    names = [GridColumn("name", "Name")]
    people = [{"id": 1, "name": "Ada"}, {"id": 2, "name": "Grace"}]

    @app.page("/")
    class Home(Page):
        def render(self):
            return Column(
                DataGrid(
                    names, people, total=3, page_size=2, caption="People", on_page=print, on_select=print, selected={1}
                ),
                DataGrid(names, [], caption="Nobody"),
                DataGrid(names, [], caption="Wait", loading=True),
                DataGrid(names, [], caption="Mine", empty="No people yet"),
                DataGrid(names, [], total=3, page=5, page_size=2, caption="Far", on_page=print),
            )

    return app


def test_the_data_grids_own_words_follow_the_visitors_language():
    with TestClient(grids_app()) as client:
        html = client.http.get("/", headers=PT).text
        for text in (
            "[pt rw.grid.rows] 1 2 3 1 2",  # first, last, count (the total, for plural forms), page, pages
            'aria-label="[pt rw.grid.pages] People"',
            ">[pt rw.grid.previous]<",
            ">[pt rw.grid.next]<",
            'aria-label="[pt rw.grid.select_all]"',
            'aria-label="[pt rw.grid.select_row] Ada"',
            "[pt rw.grid.no_rows]",
            "[pt rw.grid.empty]",
            "[pt rw.grid.loading]",
            "[pt rw.grid.no_rows_on_page] 5 2",
            "No people yet",  # text the page wrote stays as written
        ):
            assert text in html, text
        english = client.http.get("/", headers={"accept": "text/html"}).text
        for text in (
            "Rows 1 to 2 of 3, page 1 of 2",
            'aria-label="People, pages"',
            ">Previous<",
            ">Next<",
            'aria-label="Select all rows on this page"',
            'aria-label="Select Ada"',
            "No rows",
            "Nothing to show",
            "Loading…",
            "No rows on page 5 of 2",
        ):
            assert text in english, text


def test_the_pickers_refuse_in_the_visitors_language():
    app = translated_app()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Column(
                RadioGroup("Size", ["S", "M"], on_change=print),
                Combobox("Tag", ["a"], allow_custom=True, max_length=5, on_change=print),
            )

    with TestClient(app) as client:
        client.http.headers["accept-language"] = "pt"
        page = client.open("/")
        (group,) = page.dom.find_all("fieldset")
        page.fire(group.get("data-rw-on-change"), {"value": "XL"}, check=False)
        assert page.last["error"]["details"] == [{"field": "size", "message": "[pt rw.choice.not_listed]"}]
        (tag,) = [el for el in page.dom.find_all("input") if el.get("role") == "combobox"]
        page.fire(tag.get("data-rw-on-change"), {"value": "far too long"}, check=False)
        assert page.last["error"]["details"] == [{"field": "tag", "message": "[pt rw.text.too_long] 5"}]


def test_a_refused_date_is_told_in_the_visitors_language_with_the_date_in_its_form():
    app = App(
        i18n=I18n(
            {
                "en": {},
                "pt": {
                    "rw.date.required": "Escolha uma data.",
                    "rw.date.invalid": "Digite uma data válida.",
                    "rw.date.too_early": "Escolha {date:long} ou depois.",
                    "rw.date.too_late": "Escolha {date} ou antes.",
                },
            }
        )
    )

    @app.page("/")
    class Home(Page):
        def render(self):
            limits = {"min": date(2026, 3, 5), "max": date(2026, 12, 31)}
            return DatePicker("Start", required=True, on_change=print, **limits)

    with TestClient(app) as client:
        client.http.headers["accept-language"] = "pt"
        page = client.open("/")
        (control,) = page.dom.find_all("input")
        for value, message in {
            "": "Escolha uma data.",
            "soon": "Digite uma data válida.",
            "2026-03-04": "Escolha 5 de março de 2026 ou depois.",
            "2027-01-01": "Escolha 2026-12-31 ou antes.",
        }.items():
            page.fire(control.get("data-rw-on-input"), {"value": value}, check=False)
            assert page.last["error"]["details"] == [{"field": "start", "message": message}]


# -- services and sockets ---------------------------------------------------------------------------------


def test_a_services_error_answers_in_the_visitors_language():
    from rational import Forbidden

    app = translated_app()

    @app.service
    class ThingService(Service):
        @remote(method="GET")
        def locked(self) -> None:
            raise Forbidden

        @remote(method="GET")
        def broken(self) -> None:
            raise RuntimeError("secret internals")

        @remote(method="GET")
        def refused(self) -> None:
            raise FieldError("x", "Nope")

    with TestClient(app) as client:
        client.http.headers["accept-language"] = "pt"
        assert client.http.get("/api/thing/locked").json()["error"]["message"] == "[pt rw.error.forbidden]"
        assert client.http.get("/api/thing/refused").json()["error"]["message"] == "[pt rw.validation.summary]"


def test_a_sockets_refusals_answer_in_the_visitors_language():
    class Say(BaseModel):
        text: str

    class Chat(Socket):
        async def receive(self, message: Say) -> None:
            raise FieldError("text", "Not that word")

    app = translated_app()
    app.socket("/ws/chat")(Chat)
    headers = {"origin": "http://testserver", "accept-language": "pt"}
    with StarletteClient(app).websocket_connect("/ws/chat", headers=headers) as ws:
        ws.send_json({"nope": 1})
        assert ws.receive_json()["error"] == {"code": "bad_message", "message": "[pt rw.socket.invalid]"}
        ws.send_json({"text": "x" * (70 * 1024)})
        assert ws.receive_json()["error"]["message"] == "[pt rw.socket.too_large]"
        ws.send_json({"text": "hi"})
        assert ws.receive_json()["error"]["details"] == [{"field": "text", "message": "Not that word"}]


# -- the browser -------------------------------------------------------------------------------------------


def test_the_manifest_carries_only_the_browser_strings_the_app_translated():
    app = translated_app({"rw.browser.offline": "Sem conexão"})

    @app.page("/")
    class Home(Page):
        def render(self):
            return Button("x", on_click=lambda: None)

    with TestClient(app) as client:
        client.http.headers["accept-language"] = "pt"
        assert client.open("/").manifest["msg"] == {"offline": "Sem conexão"}
        client.http.headers["accept-language"] = "en"
        assert "msg" not in client.open("/").manifest  # the default catalog is English and has nothing to say
    plain = App()

    @plain.page("/")
    class Plain(Page):
        def render(self):
            return Button("x", on_click=lambda: None)

    with TestClient(plain) as client:
        assert "msg" not in client.open("/").manifest


def test_a_browser_string_reaches_the_runtime_with_its_placeholders_for_it_to_fill():
    app = translated_app(
        {
            "rw.browser.drag_dropped": "Soltou {item} em {target}",
            "rw.browser.drag_over": "{target}, {position} de {total}",
            "rw.browser.drag_cancelled": "Cancelado",
        }
    )

    @app.page("/")
    class Home(Page):
        def render(self):
            return Button("x", on_click=lambda: None)

    with TestClient(app) as client:
        client.http.headers["accept-language"] = "pt"
        assert client.open("/").manifest["msg"] == {
            "drag_dropped": "Soltou {item} em {target}",
            "drag_over": "{target}, {position} de {total}",
            "drag_cancelled": "Cancelado",
        }


def test_a_browser_string_with_a_count_brings_its_plural_forms_from_one_catalog():
    english = {"rw.browser.results.one": "One option", "rw.browser.results.other": "{count} options"}
    polish = {"rw.browser.results.few": "{count} opcje", "rw.browser.results": "{count} opcji"}
    app = App(i18n=I18n({"en": english, "pl": polish, "pt": {}}))
    assert browser_strings(_located(app, "en")) == {"results.one": "One option", "results.other": "{count} options"}
    assert browser_strings(_located(app, "pl")) == {"results.few": "{count} opcje", "results": "{count} opcji"}
    assert browser_strings(_located(app, "pt")) == browser_strings(_located(app, "en"))


def test_the_runtime_falls_back_to_the_english_text_of_each_browser_key():
    source = (ROOT / "src/rational/static/runtime.js").read_text(encoding="utf-8")
    used = set(re.findall(r'say\("(\w+)", "([^"]+)"\)', source))
    used |= set(re.findall(r'sayCount\("(\w+)", [^"]+, "([^"]+)"', source))
    assert {f"rw.browser.{name}" for name, _ in used} == set(BROWSER_KEYS)
    assert all(MESSAGES[f"rw.browser.{name}"] == english for name, english in used)


# -- Pydantic -------------------------------------------------------------------------------------------


def test_pydantic_messages_are_keyed_by_error_type_with_the_constraints_as_parameters():
    class Model(BaseModel):
        name: Annotated[str, Field(min_length=3, max_length=5)]
        tags: Annotated[list[int], Field(max_length=1)]
        age: Annotated[int, Field(ge=18)]

    from pydantic import ValidationError

    with pytest.raises(ValidationError) as caught:
        Model(name="ab", tags=[1, 2], age=3)
    found = {tuple(e["loc"]): pydantic_message(e) for e in caught.value.errors()}
    name, tags, age = found[("name",)], found[("tags",)], found[("age",)]
    assert name.key == "rw.pydantic.string_too_short" and name.params == {"min_length": 3, "count": 3}
    assert tags.key == "rw.pydantic.too_long" and tags.params["max_length"] == 1 and tags.params["count"] == 1
    assert age.key == "rw.pydantic.greater_than_equal" and age.params == {"ge": 18}
    assert name == "String should have at least 3 characters"


def test_a_value_errors_text_is_the_developers_and_is_not_keyed():
    from pydantic import ValidationError, field_validator

    class Model(BaseModel):
        name: str

        @field_validator("name")
        @classmethod
        def check(cls, value):
            raise ValueError("Pick another name")

    from rational.binding import EventValidationError

    with pytest.raises(ValidationError) as caught:
        Model(name="x")
    details = EventValidationError(caught.value).details
    assert details == [{"field": "name", "message": "Pick another name"}]
    assert type(details[0]["message"]) is str


# -- the catalog and the code cannot drift ---------------------------------------------------------------------


def expected_table() -> str:
    rows = "\n".join(f"   * - ``{key}``\n     - {text}" for key, text in MESSAGES.items())
    return f".. list-table::\n   :header-rows: 1\n   :widths: 40 60\n\n   * - Key\n     - English text\n{rows}\n"


def test_the_docs_list_every_message():
    page = (ROOT / "docs/i18n.rst").read_text(encoding="utf-8")
    assert expected_table() in page, (
        "docs/i18n.rst is out of date; its table of messages must read:\n\n" + expected_table()
    )


def python_strings(path: Path) -> list[tuple[int, str]]:
    """The string constants of a module, without docstrings, the names ``__all__`` exports or the keys of
    subscripts (``drag["item"]``): code, not text."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }
    exported = {
        id(element)
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign | ast.AnnAssign)
        and any(
            isinstance(t, ast.Name) and t.id == "__all__"
            for t in (node.targets if isinstance(node, ast.Assign) else [node.target])
        )
        and node.value is not None
        for element in ast.walk(node.value)
    }
    keys = {id(node.slice) for node in ast.walk(tree) if isinstance(node, ast.Subscript)}
    skipped = docstrings | exported | keys
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skipped
    ]


def literal_pieces(template: str) -> list[str]:
    return [text for text, _, _, _ in string.Formatter().parse(template) if text.strip()]


def test_no_message_for_visitors_is_written_out_in_the_code():
    """A sentence from the catalog in any other module is a message that skips translation."""
    sources = [p for p in (ROOT / "src/rational").rglob("*.py") if p.name != "messages.py"]
    strings = [(path, line, text) for path in sources for line, text in python_strings(path)]
    scripts = [  # those of --dev are for developers
        (p, 0, p.read_text(encoding="utf-8"))
        for p in (ROOT / "src/rational/static").glob("*.js")
        if p.name not in ("dev.js", "stylebuilder.js")
    ]
    offenders = []
    for key, template in MESSAGES.items():
        if key in {f"rw.browser.{name}" for name in ("bad_response", "offline")}:
            continue  # the runtime's English fallbacks: test_the_runtime_falls_back... pins them
        pieces = literal_pieces(template)
        for raw in pieces:
            piece = raw.strip()
            for path, line, text in strings:
                if (len(piece) < 12 and len(pieces) == 1 and text == piece) or (len(piece) >= 12 and piece in text):
                    offenders.append(f"{path.relative_to(ROOT)}:{line} writes out {key}: {piece!r}")
    assert not offenders, "\n".join(offenders)
    # The browser runtime may spell a message only as the fallback of say().
    for path, _, text in scripts:
        for key, template in MESSAGES.items():
            if template in text and not key.startswith("rw.browser."):
                offenders.append(f"{path.name} writes out {key}")
    assert not offenders, "\n".join(offenders)


def test_known_messages_that_once_bypassed_the_catalog_are_in_it():
    known = [
        "Please correct the highlighted fields",
        "This page expired",
        "Page not found",
        "Too many requests; try again in {count} s",
        "Please confirm you are not a robot",
        "Please sign in to view this page",
    ]
    assert set(known) <= set(MESSAGES.values())
