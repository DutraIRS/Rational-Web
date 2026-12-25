"""The admin panel in a real browser: find a row, edit it, add one and delete with the confirmation."""

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.pool import NullPool

from rational import App, Page, Text, role
from rational.admin import Admin
from rational.backend.database import Database, Repository
from tests.browser._support import axe_problems, collect_errors, playwright, serve
from tests.browser.test_a11y import AUDIT

pytestmark = pytest.mark.browser


def blocking(coro):
    """Run a coroutine to its end: in a thread, as Playwright's own loop runs in this one."""
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(asyncio.run, coro).result()


class Base(DeclarativeBase):
    pass


class Book(Base):
    __tablename__ = "books"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(100))
    pages: Mapped[int] = mapped_column(default=0)
    lent: Mapped[bool] = mapped_column(default=False)


@pytest.fixture
def site(browser, tmp_path):
    db = Database(f"sqlite+aiosqlite:///{(tmp_path / 'books.db').as_posix()}", poolclass=NullPool)

    async def setup():
        await db.create_all(Base)
        for title in ("Dune", "Emma", "Ulysses"):
            await Repository(db, Book).add(title=title, pages=len(title) * 100)

    blocking(setup())
    app = App(secret_key="k" * 40, title="Library")

    @app.authenticate
    def who(ctx):
        session = ctx.peek_session()
        return session.user if session is not None else None

    app.roles(lambda user: {"admin"} if user == "ada" else set())

    @app.page("/login")
    class Login(Page):
        def mount(self):
            self.context.session.login("ada")

        def render(self):
            return Text("signed in")

    admin = Admin(app, db, auth=role("admin"))
    admin.register(Book)

    @admin.page("review", label="Review", summary=lambda: "2 books wait")
    class Review(Page):
        def render(self):
            return admin.frame("Review", Text("Nothing is wrong with them."), here="review")

    server, thread, url = serve(app)
    page = browser.new_page()
    page.errors = collect_errors(page)
    page.goto(f"{url}/login")
    yield page, url, db
    assert page.errors == []
    page.close()
    server.should_exit = True
    thread.join(timeout=5)


def titles(db):
    return [b.title for b in blocking(Repository(db, Book).find(order_by=Book.id))]


def test_search_edit_add_and_delete_with_the_confirmation(site):
    page, url, db = site
    expect = playwright.expect
    page.goto(f"{url}/admin")
    expect(page).to_have_title("Admin")
    assert page.evaluate(AUDIT) == []
    page.get_by_role("navigation", name="Admin").get_by_role("link", name="Book").click()
    expect(page.get_by_role("table", name="Book")).to_be_visible()
    assert page.evaluate(AUDIT) == []

    page.get_by_label("Search the rows").fill("uly")
    expect(page.get_by_role("cell", name="Dune")).to_have_count(0)
    expect(page).to_have_url(f"{url}/admin/books?q=uly")  # the search is in the URL
    page.get_by_role("link", name="3", exact=True).click()

    expect(page.get_by_label("Title")).to_have_value("Ulysses")
    expect(page).to_have_title("Book 3 - Admin")
    assert page.evaluate(AUDIT) == []
    page.get_by_label("Title").fill("Ulysses (annotated)")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("status")).to_have_text("Saved.")
    assert titles(db)[2] == "Ulysses (annotated)"

    page.get_by_role("link", name="Back to the list").click()
    page.get_by_role("link", name="Add a row").click()
    page.get_by_label("Title").fill("Persuasion")
    page.get_by_label("Pages").fill("249")
    page.get_by_role("button", name="Save").click()
    expect(page).to_have_url(f"{url}/admin/books/4")  # its own page now: the row was added
    expect(page.get_by_label("Title")).to_have_value("Persuasion")
    assert titles(db)[3] == "Persuasion"

    page.once("dialog", lambda dialog: dialog.dismiss())  # changed their mind: nothing is deleted
    page.get_by_role("button", name="Delete").click()
    page.wait_for_timeout(300)
    assert len(titles(db)) == 4
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Delete").click()
    expect(page).to_have_url(f"{url}/admin/books")
    assert titles(db) == ["Dune", "Emma", "Ulysses (annotated)"]


def test_axe_finds_nothing_in_the_panel(site):
    page, url, _ = site
    expect = playwright.expect
    for path in ("", "/review", "/books", "/books?q=nothing-like-this", "/books/3", "/books/new"):
        page.goto(f"{url}/admin{path}")
        expect(page.get_by_role("navigation", name="Admin")).to_be_visible()
        assert axe_problems(page) == [], path
    page.get_by_label("Title").fill("Persuasion")
    page.get_by_label("Pages").evaluate(
        "(el) => { el.type = 'text'; }"
    )  # so that the server refuses it, not the browser
    page.get_by_label("Pages").fill("many")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Input should be a valid integer")).to_be_visible()
    assert axe_problems(page) == []


def test_selected_rows_are_deleted_after_confirming(site):
    page, url, db = site
    expect = playwright.expect
    page.goto(f"{url}/admin/books")
    delete = page.get_by_role("button", name="Delete the selected rows")
    expect(delete).to_have_count(0)  # nothing selected, nothing to delete
    page.get_by_role("checkbox", name="Select 1").check()
    page.get_by_role("checkbox", name="Select 2").check()
    expect(delete).to_be_visible()
    page.once("dialog", lambda dialog: dialog.accept())
    delete.click()
    expect(page.get_by_role("status")).to_have_text("Rows deleted: 2")
    assert titles(db) == ["Ulysses"]


def test_a_page_of_your_own_opens_from_the_home_page_and_the_menu(site):
    page, url, _ = site
    expect = playwright.expect
    page.goto(f"{url}/admin")
    expect(page.get_by_text("2 books wait")).to_be_visible()
    page.get_by_role("main").get_by_role("link", name="Review").click()
    expect(page).to_have_url(f"{url}/admin/review")
    expect(page).to_have_title("Review - Admin")
    tab = page.get_by_role("navigation", name="Admin").get_by_role("link", name="Review")
    expect(tab).to_have_attribute("aria-current", "page")
    assert page.evaluate(AUDIT) == []
