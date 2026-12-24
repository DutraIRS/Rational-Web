"""Content collections: Markdown files with front matter as typed entries, rendered safely, served as pages."""

from datetime import date

import pytest
from pydantic import BaseModel

from rational import App, NotFound, Page
from rational.content import Collection, ContentError, Heading, slugify
from rational.testing import TestClient


class Post(BaseModel):
    title: str
    date: date
    tags: list[str] = []


def write(folder, name, text):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def blog(tmp_path):
    write(tmp_path, "hello.md", "---\ntitle: Hello\ndate: 2026-03-05\ntags: [intro]\n---\n# Hello\n\nFirst *post*.\n")
    write(tmp_path, "2026/second.md", "---\ntitle: Second\ndate: 2026-04-01\n---\n## Part one\n\ntext\n")
    write(tmp_path, "wip.md", "---\ntitle: Not yet\ndate: 2026-05-01\ndraft: true\n---\nsoon\n")
    write(tmp_path, "notes.txt", "not markdown: ignored")
    return tmp_path


def test_entries_have_a_slug_typed_front_matter_and_html(blog):
    posts = Collection(blog, schema=Post)
    assert [e.slug for e in posts] == ["2026/second", "hello"] and len(posts) == 2
    hello = posts.get("hello")
    assert hello.meta == Post(title="Hello", date=date(2026, 3, 5), tags=["intro"])
    assert hello.html == '<h1 id="hello">Hello</h1>\n<p>First <em>post</em>.</p>\n'
    assert hello.body.startswith("# Hello") and hello.path == blog / "hello.md"
    assert posts.get("/2026/second/").meta.title == "Second" and posts.get("missing") is None


def test_without_a_schema_the_front_matter_is_a_mapping(blog):
    assert Collection(blog).get("hello").meta == {"title": "Hello", "date": date(2026, 3, 5), "tags": ["intro"]}


def test_drafts_are_left_out_unless_asked_for(blog):
    assert Collection(blog, schema=Post).get("wip") is None
    assert Collection(blog, schema=Post, drafts=True).get("wip").meta.title == "Not yet"


def test_sorting_and_paths(blog):
    posts = Collection(blog, schema=Post)
    assert [e.meta.title for e in posts.all(key=lambda e: e.meta.date, reverse=True)] == ["Second", "Hello"]
    assert posts.paths() == [{"slug": "2026/second"}, {"slug": "hello"}]


def test_raw_html_is_shown_as_text_unless_allowed(tmp_path):
    write(tmp_path, "x.md", "<script>alert(1)</script>\n\n<b>bold</b> and [link](javascript:alert(1))\n")
    html = Collection(tmp_path).get("x").html
    assert "<script>" not in html and "&lt;script&gt;" in html and "<b>" not in html
    assert 'href="javascript' not in html  # never a link
    trusted = Collection(tmp_path, allow_html=True).get("x").html
    assert "<b>bold</b>" in trusted and 'href="javascript' not in trusted


def test_headings_get_anchors_for_a_table_of_contents(tmp_path):
    write(tmp_path, "doc.md", "# Getting started\n\n## Install `rational`\n\n## Getting started\n\n### Café crème\n")
    entry = Collection(tmp_path).get("doc")
    assert entry.headings == (
        Heading(1, "Getting started", "getting-started"),
        Heading(2, "Install rational", "install-rational"),
        Heading(2, "Getting started", "getting-started-1"),  # unique on the page
        Heading(3, "Café crème", "café-crème"),
    )
    assert '<h2 id="getting-started-1">' in entry.html
    assert slugify("  !!  ") == "section"


def test_tables_and_strikethrough(tmp_path):
    write(tmp_path, "t.md", "| a | b |\n|---|---|\n| 1 | 2 |\n\n~~old~~\n")
    html = Collection(tmp_path).get("t").html
    assert "<table>" in html and "<td>1</td>" in html and "<s>old</s>" in html


def test_index_files_take_their_folders_url(tmp_path):
    write(tmp_path, "index.md", "home")
    write(tmp_path, "guide/index.md", "guide")
    assert [e.slug for e in Collection(tmp_path)] == ["", "guide"]


def test_bad_files_are_reported_with_their_path(tmp_path):
    write(tmp_path, "a.md", "---\ntitle: A\ndate: not a date\n---\nx")
    with pytest.raises(ContentError, match=r"a\.md: date: Input should be a valid date"):
        Collection(tmp_path, schema=Post).all()
    write(tmp_path, "a.md", "---\n[unclosed\n---\nx")
    with pytest.raises(ContentError, match="not valid YAML"):
        Collection(tmp_path).all()
    write(tmp_path, "a.md", "---\n- a list\n---\nx")
    with pytest.raises(ContentError, match="must be a mapping"):
        Collection(tmp_path).all()
    (tmp_path / "a.md").unlink()
    write(tmp_path, "my post.md", "x")
    with pytest.raises(ContentError, match="cannot be part of a URL"):
        Collection(tmp_path).all()
    with pytest.raises(ContentError, match="is not a folder"):
        Collection(tmp_path / "nowhere").all()


def test_two_files_with_one_url_are_refused(tmp_path):
    write(tmp_path, "guide.md", "a")
    write(tmp_path, "guide/index.md", "b")
    with pytest.raises(ContentError, match="has the same URL"):
        Collection(tmp_path).all()


def test_files_are_read_once_until_reload(blog):
    posts = Collection(blog, schema=Post)
    assert posts.get("hello").meta.title == "Hello"
    write(blog, "hello.md", "---\ntitle: Changed\ndate: 2026-03-05\n---\n")
    assert posts.get("hello").meta.title == "Hello"
    posts.reload()
    assert posts.get("hello").meta.title == "Changed"


def test_a_collection_served_as_pages(blog):
    posts = Collection(blog, schema=Post)
    app = App()

    @app.page("/blog/{slug:path}", paths=posts.paths)
    class BlogPost(Page):
        slug: str

        def render(self):
            entry = posts.get(self.slug)
            if entry is None:
                raise NotFound("no such post")
            return entry.article()

    client = TestClient(app)
    page = client.open("/blog/2026/second")
    (article,) = page.dom.find_all("article")
    assert article.find_all("h2")[0].get("id") == "part-one"
    assert client.open("/blog/nothing").status_code == 404


def test_a_byte_order_mark_does_not_publish_a_draft(tmp_path):
    (tmp_path / "wip.md").write_text("---\ntitle: Not yet\ndraft: true\n---\nsoon\n", encoding="utf-8-sig")
    assert list(Collection(tmp_path)) == []


def test_every_heading_gets_an_id_of_its_own(tmp_path):
    write(tmp_path, "a.md", "# Setup\n\n# Setup\n\n# Setup 1\n\n# Setup\n")
    anchors = [heading.id for heading in Collection(tmp_path).get("a").headings]
    assert len(set(anchors)) == 4 and anchors[:2] == ["setup", "setup-1"]
