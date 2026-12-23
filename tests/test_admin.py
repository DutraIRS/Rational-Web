"""The admin panel: pages generated from SQLAlchemy models, behind auth, that list, search, add, edit and
delete rows."""

import asyncio
import datetime
import enum
import json
import logging
import uuid

import pytest
import sqlalchemy
from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import NullPool

from rational import App, Button, Page, State, role
from rational import Text as TextNode
from rational.admin import Admin
from rational.backend.database import Database, Repository
from rational.testing import TestClient

SECRET = "s" * 40


class Base(DeclarativeBase):
    pass


class Mood(enum.Enum):
    calm = "calm"
    busy = "busy"


class Note(Base):
    __tablename__ = "notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(80), unique=True)
    body: Mapped[str | None] = mapped_column(Text)
    stars: Mapped[int] = mapped_column(default=0)
    done: Mapped[bool] = mapped_column(default=False)
    due: Mapped[datetime.date | None]
    mood: Mapped[Mood] = mapped_column(default=Mood.calm)
    password_hash: Mapped[str] = mapped_column(default="x")


class Tag(Base):
    __tablename__ = "blog_tags"
    slug: Mapped[str] = mapped_column(String(20), primary_key=True)
    note_id: Mapped[int | None] = mapped_column(ForeignKey("notes.id"))


class Pair(Base):
    __tablename__ = "pairs"
    __table_args__ = (UniqueConstraint("a", "b"),)
    a: Mapped[int] = mapped_column(primary_key=True)
    b: Mapped[int] = mapped_column(primary_key=True)


class Thing(Base):
    __tablename__ = "things"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(20))


PEOPLE = {"ada": {"admin"}, "bob": set()}


def make(tmp_path, **register):
    db = Database(f"sqlite+aiosqlite:///{(tmp_path / 'admin.db').as_posix()}", poolclass=NullPool)
    asyncio.run(db.create_all(Base))
    app = App(secret_key=SECRET)

    @app.authenticate
    def who(ctx):
        session = ctx.peek_session()
        name = session.user if session is not None else None
        return name if name in PEOPLE else None

    app.roles(lambda name: PEOPLE[name])

    @app.page("/login/{name}")
    class Login(Page):
        name: str = ""

        def mount(self):
            self.context.session.login(self.name)

        def render(self):
            return TextNode("signed in")

    admin = Admin(app, db, auth=role("admin"))
    admin.register(Note, **register)
    admin.register(Tag)
    return app, db, admin


def client(app, name="ada"):
    c = TestClient(app)
    if name:
        c.open(f"/login/{name}")
    return c


def seed(db, count=3):
    async def go():
        notes = Repository(db, Note)
        return [(await notes.add(title=f"note {i}", stars=i, body="Long text" if i == 1 else None)).id
                for i in range(count)]  # fmt: skip

    return asyncio.run(go())


def rows(db):
    return asyncio.run(Repository(db, Note).find(order_by=Note.id))


def events(caplog):
    """The changes the admin logged: what, who, which row."""
    return [(r.rational_event, r.rational_user, r.rational_key) for r in caplog.records if hasattr(r, "rational_key")]


def test_an_admin_panel_needs_auth_and_a_database():
    with pytest.raises(ValueError, match="auth="):
        Admin(App(), Database("sqlite+aiosqlite://"), auth=None)
    with pytest.raises(ValueError, match="needs a database"):
        Admin(App(), auth=role("admin"))
    app = App(database="sqlite+aiosqlite://")
    assert Admin(app, auth=role("admin")).db is app.db  # the app's own


def test_only_the_role_it_names_gets_in_on_every_page(tmp_path):
    app, db, _ = make(tmp_path)
    (key,) = seed(db, 1)
    for url in ("/admin", "/admin/notes", "/admin/notes/new", f"/admin/notes/{key}", "/admin/blog-tags"):
        assert client(app, None).http.get(url, follow_redirects=False).status_code in (303, 401), url
        assert client(app, "bob").http.get(url).status_code == 403, url
        assert client(app).open(url).status_code == 200, url


def test_the_index_links_every_model_with_its_rows(tmp_path):
    app, db, _ = make(tmp_path)
    seed(db, 3)
    page = client(app).open("/admin")
    assert "Rows: 3" in page.text and "Rows: 0" in page.text
    links = {a.get("href") for a in page.dom.find_all("a")}
    assert {"/admin", "/admin/notes", "/admin/blog-tags"} <= links


def test_the_list_shows_rows_hides_secrets_and_links_each_row(tmp_path):
    app, db, _ = make(tmp_path)
    keys = seed(db, 3)
    page = client(app).open("/admin/notes")
    headers = " ".join(th.text for th in page.dom.find_all("th"))
    assert "Title" in headers and "Password" not in headers and "x" not in [td.text for td in page.dom.find_all("td")]
    assert "note 2" in page.text and "calm" in page.text  # an enum shows its value
    done = page.dom.find_all("input", **{"aria-label": "Done"})
    assert len(done) == 3 and all("disabled" in box.attrs and "checked" not in box.attrs for box in done)
    assert f"/admin/notes/{keys[0]}" in {a.get("href") for a in page.dom.find_all("a")}


def test_search_sort_and_pages_reach_the_database_and_the_url(tmp_path):
    app, db, admin = make(tmp_path)
    admin.page_size = 2
    seed(db, 5)
    page = client(app).open("/admin/notes")
    assert "note 1" in page.text and "note 2" not in page.text
    page.click("Next")
    assert "note 2" in page.text and "note 0" not in page.text
    page.click("Stars")
    page.click("Stars")  # descending
    assert "note 4" in page.text and "note 0" not in page.text
    page.input("Search the rows", "NOTE 3")
    assert "note 3" in page.text and "note 4" not in page.text
    page.input("Search the rows", "100%")  # a literal percent sign, not a wildcard
    assert "No rows yet" in page.text
    assert client(app).open("/admin/notes?q=note+1").text.count("note 1") >= 1  # the search is in the URL


def test_a_new_row_is_added_and_opens_its_page(tmp_path, caplog):
    app, db, _ = make(tmp_path)
    page = client(app).open("/admin/notes/new")
    assert page.field("Title") is not None and page.dom.find_all("textarea")  # Text gets a textarea
    with pytest.raises(LookupError):
        page.field("Id")  # the database numbers rows
    with pytest.raises(LookupError):
        page.field("Password hash")
    with caplog.at_level(logging.INFO, logger="rational"):
        reply = page.submit({"title": "fresh", "body": "", "stars": "4", "due": "2026-12-24", "mood": "busy"})
    (row,) = rows(db)
    assert (row.title, row.body, row.stars, row.due, row.mood) == ("fresh", None, 4, datetime.date(2026, 12, 24),
                                                                   Mood.busy)  # fmt: skip
    assert row.password_hash == "x"  # never touched
    assert {"op": "navigate", "url": f"/admin/notes/{row.id}"} in reply.get("actions", [])
    assert ("admin.added", "ada", str(row.id)) in events(caplog)


def test_a_required_field_left_empty_is_refused_and_a_database_refusal_says_so(tmp_path):
    app, db, _ = make(tmp_path)
    seed(db, 1)
    page = client(app).open("/admin/notes/new")
    bad = page.submit({"title": "fine", "stars": "lots"}, check=False)
    assert bad["error"]["code"] == "validation_error"
    page.submit({"title": "note 0"})  # unique: the database refuses it
    assert "Not saved" in page.text and len(rows(db)) == 1
    long = page.submit({"title": "t" * 81}, check=False)  # String(80)
    assert long["error"]["code"] == "validation_error"


def test_a_row_is_edited_and_deleted_from_its_page(tmp_path, caplog):
    app, db, _ = make(tmp_path)
    key, other = seed(db, 2)
    page = client(app).open(f"/admin/notes/{key}")
    assert page.field("Title").get("value") == "note 0"
    with pytest.raises(LookupError):
        page.field("Id")  # the key stays what it is
    page.submit({"title": "renamed", "stars": "9", "body": "", "due": "", "mood": "calm"})
    assert "Saved." in page.text and page.field("Title").get("value") == "renamed"
    assert (rows(db)[0].title, rows(db)[0].stars) == ("renamed", 9)
    page.submit({"title": "note 1", "stars": "0", "mood": "calm"})  # taken by the other row
    assert "Not saved" in page.text and rows(db)[0].title == "renamed"
    with caplog.at_level(logging.INFO, logger="rational"):
        reply = page.click("Delete")
    assert [r.id for r in rows(db)] == [other]
    assert {"op": "navigate", "url": "/admin/notes"} in reply.get("actions", [])
    assert ("admin.deleted", "ada", str(key)) in events(caplog)


def test_deleting_asks_first(tmp_path):
    app, db, _ = make(tmp_path)
    (key,) = seed(db, 1)
    page = client(app).open(f"/admin/notes/{key}")
    button = page.find("Delete", "click")
    assert "confirm" in str(button.attrs) and "Delete for good?" in str(button.attrs)


def test_selected_rows_are_deleted_together(tmp_path):
    app, db, _ = make(tmp_path)
    keys = seed(db, 3)
    page = client(app).open("/admin/notes")
    for key in (keys[0], keys[2]):
        (box,) = page.dom.find_all("input", **{"aria-label": f"Select {key}"})
        page.fire(box.attrs["data-rw-on-change"], {"value": True})
    page.click("Delete the selected rows")
    assert [r.id for r in rows(db)] == [keys[1]] and "Rows deleted: 2" in page.text


def test_a_missing_or_malformed_key_is_not_found(tmp_path):
    app, _, _ = make(tmp_path)
    assert client(app).open("/admin/notes/999").status_code == 404
    assert client(app).open("/admin/notes/abc").status_code == 404


def test_a_text_key_is_quoted_in_links_and_editable_pages_keep_it(tmp_path):
    app, db, _ = make(tmp_path)
    asyncio.run(Repository(db, Tag).add(slug="a b/c"))
    page = client(app).open("/admin/blog-tags")
    assert "/admin/blog-tags/a%20b%2Fc" in {a.get("href") for a in page.dom.find_all("a")}
    row = client(app).open("/admin/blog-tags/a%20b%2Fc")
    assert row.status_code == 200 and "a b/c" in row.text


def test_register_options_choose_columns_fields_and_search(tmp_path):
    app, db, admin = make(tmp_path, columns=["title"], fields=["title"], readonly=["stars"], search=["body"])
    spec = admin.models["notes"]
    assert [f.name for f in spec.columns] == ["id", "title"]  # the key is always there
    assert list(spec.edit_form.model_fields) == ["title"] and [f.name for f in spec.search] == ["body"]
    (key,) = seed(db, 1)
    page = client(app).open(f"/admin/notes/{key}")
    assert "Stars" in page.text  # read-only: shown as text


def test_misuse_fails_when_the_app_starts(tmp_path):
    _, _, admin = make(tmp_path)
    with pytest.raises(TypeError, match="primary key of one column"):
        admin.register(Pair)
    with pytest.raises(ValueError, match="no column nope"):
        admin.register(Note, columns=["nope"])
    with pytest.raises(ValueError, match="already has pages"):
        admin.register(Note)


def test_the_edit_form_shows_what_the_row_holds_and_its_state_is_plain_data(tmp_path):
    app, db, admin = make(tmp_path)
    row = asyncio.run(Repository(db, Note).add(title="t", due=datetime.date(2026, 1, 2), mood=Mood.busy, done=True))
    page = client(app).open(f"/admin/notes/{row.id}")
    assert page.field("Due").get("value") == "2026-01-02" and "checked" in page.field("Done").attrs
    assert page.dom.find_all("option", selected="")[0].get("value") == "busy"
    held = admin.models["notes"].values(row)
    assert json.loads(json.dumps(held)) == held  # plain data: page snapshots and hot reload can keep it


def test_a_uuid_key_is_read_from_the_url_as_a_uuid(tmp_path):
    app, db, admin = make(tmp_path)
    admin.register(Thing)
    things = Repository(db, Thing)
    keep, drop = (asyncio.run(things.add(name=n)) for n in ("keep", "drop"))
    page = client(app).open(f"/admin/things/{keep.id}")
    assert page.status_code == 200 and page.field("Name").get("value") == "keep"
    assert client(app).open("/admin/things/not-a-uuid").status_code == 404
    listing = client(app).open("/admin/things")
    (box,) = listing.dom.find_all("input", **{"aria-label": f"Select {drop.id}"})
    listing.fire(box.attrs["data-rw-on-change"], {"value": True})
    listing.click("Delete the selected rows")
    assert [t.name for t in asyncio.run(things.find())] == ["keep"]


def test_every_page_keeps_its_content_off_the_window_edges(tmp_path):
    app, db, _ = make(tmp_path)
    seed(db, 1)
    browser = client(app)
    for path in ("/admin", "/admin/notes", "/admin/notes/new", "/admin/notes/1"):
        page = browser.open(path)
        (main,) = page.dom.find_all("main")
        box = main.parent  # the box that centres the page's content
        css = "".join(style.text for style in page.dom.find_all("style"))
        rule = css.split(f".{box.get('class')}{{", 1)[1].split("}", 1)[0]
        rule = rule.replace(" ", "")
        assert "padding-left" in rule or "padding-inline" in rule, (path, rule)
        assert "margin-left:auto" in rule or "margin-inline:auto" in rule, (path, rule)


def test_each_model_validates_its_own_form(tmp_path):
    # Every model's pages come from one factory, so their handlers share a code object.
    app, db, _ = make(tmp_path)
    seed(db, 1)
    browser = client(app)
    browser.open("/admin/notes/new").submit({"title": "second", "stars": "1", "mood": "calm"})
    browser.open("/admin/blog-tags/new").submit({"slug": "python"})
    page = browser.open("/admin/blog-tags/python")
    assert page.status_code == 200 and "python" in page.text
    browser.open("/admin/notes/1").submit({"title": "renamed", "stars": "2", "mood": "busy"})
    browser.open("/admin/blog-tags/python").submit({"note_id": "1"})
    assert [row.title for row in rows(db)] == ["renamed", "second"]


def test_the_bar_marks_the_current_model_and_delete_waits_for_a_selection(tmp_path):
    app, db, _ = make(tmp_path)
    seed(db, 2)
    browser = client(app)
    index = browser.open("/admin")
    assert {"/admin/notes/new", "/admin/blog-tags/new"} <= {a.get("href") for a in index.dom.find_all("a")}
    assert not index.dom.find_all("a", **{"aria-current": "page"})  # no model is the current one
    listing = browser.open("/admin/notes")
    (here,) = listing.dom.find_all("a", **{"aria-current": "page"})
    assert here.get("href") == "/admin/notes"
    assert "Delete the selected rows" not in listing.text  # nothing selected yet
    (box,) = listing.dom.find_all("input", **{"aria-label": "Select 1"})
    listing.fire(box.attrs["data-rw-on-change"], {"value": True})
    assert "Delete the selected rows" in listing.text


# -- row actions -------------------------------------------------------------------------------------------


def test_an_action_runs_on_a_row_shows_its_message_and_is_logged(tmp_path, caplog):
    done = []

    async def approve(row):
        done.append(row.title)
        return f"approved {row.title}"

    app, db, _ = make(tmp_path, actions={"Approve": approve})
    (key,) = seed(db, 1)
    page = client(app).open(f"/admin/notes/{key}")
    assert "Approve" in page.text
    with caplog.at_level(logging.INFO, logger="rational"):
        page.click("Approve")
    assert done == ["note 0"]
    assert "approved note 0" in page.text  # the action's message
    assert ("admin.action", "ada", str(key)) in events(caplog)


def test_an_action_without_a_message_says_done_and_an_unknown_one_is_refused(tmp_path):
    async def star(row): ...

    app, db, admin = make(tmp_path, actions={"Star": star})
    (key,) = seed(db, 1)
    page = client(app).open(f"/admin/notes/{key}")
    page.click("Star")
    assert "Done." in page.text
    with pytest.raises(ValueError, match="not an action"):
        asyncio.run(admin.models["notes"].run("Nope", key, "ada"))


def test_an_action_runs_for_every_selected_row_on_the_list(tmp_path):
    seen = []

    async def poke(row):
        seen.append(row.id)

    app, db, _ = make(tmp_path, actions={"Poke the rows": poke})
    keys = seed(db, 3)
    page = client(app).open("/admin/notes")
    assert "Poke the rows" not in page.text  # nothing selected yet, nothing to run it on
    for key in (keys[0], keys[2]):
        (box,) = page.dom.find_all("input", **{"aria-label": f"Select {key}"})
        page.fire(box.attrs["data-rw-on-change"], {"value": True})
    page.click("Poke the rows")
    assert sorted(seen) == [keys[0], keys[2]] and "Ran on 2 rows" in page.text


def test_bad_actions_are_refused_when_the_model_is_registered(tmp_path):
    async def approve(row): ...

    with pytest.raises(ValueError, match="needs the label"):
        make(tmp_path, actions={"": approve})
    with pytest.raises(TypeError, match="takes the row"):
        make(tmp_path, actions={"Approve": "nope"})


def test_saving_does_not_undo_what_somebody_else_changed_meanwhile(tmp_path):
    app, db, _ = make(tmp_path)
    (key, *_) = seed(db, 1)
    theirs = client(app).open(f"/admin/notes/{key}")
    ours = client(app).open(f"/admin/notes/{key}")
    ours.submit({"title": "note 0", "done": True, "stars": "0", "body": "", "due": "", "mood": "calm"})
    theirs.submit({"title": "renamed", "done": False, "stars": "0", "body": "", "due": "", "mood": "calm"})
    (row,) = rows(db)
    assert (row.title, row.done) == ("renamed", True)


def test_a_row_the_database_keeps_is_said_and_the_others_go(tmp_path, caplog):
    app, db, _ = make(tmp_path)

    @sqlalchemy.event.listens_for(db.engine.sync_engine, "connect")
    def enforce(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    keys = seed(db, 3)
    asyncio.run(Repository(db, Tag).add(slug="t", note_id=keys[1]))
    page = client(app).open("/admin/notes")
    page.fire(page.dom.find_all("thead")[0].find_all("input")[0].attrs["data-rw-on-change"], {"value": True})
    page.click("Delete the selected rows")
    assert [r.id for r in rows(db)] == [keys[1]]
    assert "Not deleted: 1." in page.text and page.html.count('role="alert"') == 1
    edit = client(app).open(f"/admin/notes/{keys[1]}")
    edit.click("Delete")
    assert "Not saved" in edit.text and len(rows(db)) == 1


def test_a_key_no_column_can_hold_is_not_found(tmp_path):
    app, _, _ = make(tmp_path)
    assert client(app).http.get("/admin/notes/" + "9" * 30).status_code == 404


def test_recovery_codes_are_as_secret_as_passwords():
    from rational.admin import SENSITIVE

    assert all(SENSITIVE.search(name) for name in ("recovery_codes", "totp_secret", "otp", "credential_id"))


class Switch(Base):
    __tablename__ = "switches"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(20))
    on: Mapped[bool] = mapped_column(default=True)
    on_in_sql: Mapped[bool] = mapped_column(server_default=sqlalchemy.true())
    on_as_text: Mapped[bool] = mapped_column(server_default="1")
    off: Mapped[bool] = mapped_column(default=False)
    computed: Mapped[bool] = mapped_column(default=lambda: True)
    plain: Mapped[bool]
    unknown: Mapped[bool | None]


def test_a_boolean_starts_as_its_column_default_and_can_be_unticked(tmp_path):
    app, _, admin = make(tmp_path)
    switches = admin.register(Switch)
    view = client(app).open("/admin/switches/new")
    ticked = {box.get("name") for box in view.dom.find_all("input", type="checkbox") if "checked" in box.attrs}
    assert ticked == {"on", "on_in_sql", "on_as_text"}  # a function's answer is not known yet: unticked
    view.submit({"name": "as shown"})
    client(app).open("/admin/switches/new").submit({"name": "unticked", "on": False})
    # what a browser sends for a form with every box unticked: only the text
    form = (view := client(app).open("/admin/switches/new")).dom.find_all("form")[0]
    view.fire(form.attrs["data-rw-on-submit"], {"form": {"name": "none"}})
    shown, unticked, none = asyncio.run(switches.repo.find(order_by=Switch.id))
    assert (shown.on, shown.on_in_sql, shown.on_as_text, shown.off, shown.plain) == (True, True, True, False, False)
    assert (unticked.on, unticked.on_in_sql) == (False, True)
    assert not (none.on or none.on_in_sql or none.on_as_text)


def test_saving_a_row_keeps_a_boolean_that_is_null(tmp_path):
    app, _, admin = make(tmp_path)
    switches = admin.register(Switch)
    key = asyncio.run(switches.repo.add(name="a", plain=False, unknown=None)).id
    view = client(app).open(f"/admin/switches/{key}")
    view.submit({"name": "b"})
    row = asyncio.run(switches.repo.get(key))
    assert (row.name, row.unknown, row.on) == ("b", None, True)
    view.submit({"name": "b", "unknown": True})
    view.submit({"name": "b", "unknown": False})
    assert asyncio.run(switches.repo.get(key)).unknown is False  # unticked by a person: an answer


def own_page(admin, slug="review", **options):
    class Review(Page):
        ran = State(0)

        def run(self):
            self.ran += 1

        def render(self):
            return admin.frame("Review", Button("Run", on_click=self.run), TextNode(f"ran {self.ran}"), here="review")

    return admin.page(slug, **options)(Review)


def test_a_page_of_your_own_is_in_the_menu_and_on_the_home_page(tmp_path):
    app, _, admin = make(tmp_path)

    async def waiting():
        return "2 wait"

    own_page(admin, summary=waiting)
    ada = client(app)
    for url in ("/admin", "/admin/notes", "/admin/diagrams", "/admin/review"):
        view = ada.open(url)
        (tab,) = [a for a in view.dom.find_all("nav")[0].find_all("a") if a.get("href") == "/admin/review"]
        assert tab.text == "Review", url
        assert (tab.get("aria-current") == "page") is (url == "/admin/review"), url
    home = ada.open("/admin").dom.find_all("main")[0]
    assert "2 wait" in home.text and [a.text for a in home.find_all("a", href="/admin/review")] == ["Review"]
    review = ada.open("/admin/review")
    assert review.dom.find_all("title")[0].text == "Review - Admin"
    review.click("Run")
    assert "ran 1" in review.text


def test_a_page_of_your_own_asks_for_the_panels_auth_and_its_own(tmp_path):
    app, _, admin = make(tmp_path)
    own_page(admin)

    @admin.page("owners", label="Owners only")
    class Owners(Page):
        auth = role("owner")  # an admin who is no owner stays out

        def render(self):
            return admin.frame("Owners", here="owners")

    assert client(app, None).http.get("/admin/review", follow_redirects=False).status_code in (303, 401)
    assert client(app, "bob").http.get("/admin/review").status_code == 403
    assert client(app).http.get("/admin/review").status_code == 200
    assert client(app).http.get("/admin/owners").status_code == 403
    assert "Owners only" in client(app).open("/admin").text


def test_a_page_of_your_own_needs_a_free_address(tmp_path):
    _, _, admin = make(tmp_path)
    own_page(admin)
    for taken in ("notes", "diagrams", "review"):
        with pytest.raises(ValueError, match=f"already has pages at /admin/{taken}"):
            own_page(admin, taken)
    for bad in ("", "a/b", "{pk}", "a b", "/review"):
        with pytest.raises(ValueError, match="one part of a path"):
            own_page(admin, bad)
    own_page(admin, "switches")
    with pytest.raises(ValueError, match="already has pages at /admin/switches"):
        admin.register(Switch)
    with pytest.raises(TypeError, match="Page subclasses"):
        admin.page("thing")(Thing)
    assert list(admin.pages) == ["review", "switches"]  # what was refused left nothing behind
