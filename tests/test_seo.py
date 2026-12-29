"""Search engines and link previews: head tags, sitemap.xml, robots.txt and their export."""

import asyncio
import json
import re
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from rational import App, Page, Text
from rational.export import export_site
from rational.seo import Seo, structured
from rational.testing import TestClient


def site():
    app = App(title="Shop")
    Seo(app, site_url="https://me.github.io/shop/", image="/assets/preview.png", twitter="@shop", disallow=["/admin"])

    @app.page("/")
    class Home(Page):
        title = "Shop"
        description = 'Fine "things" & more'

        def render(self):
            return Text("Home")

    @app.page("/{lang}/products/{slug}.html", paths=[{"lang": "en", "slug": "mug"}, {"lang": "es", "slug": "mug"}])
    class Product(Page):  # {lang} sets the page's language
        slug: str

        def mount(self):
            self.title = f"Mug ({self.lang})"
            self.image = "https://cdn.example/mug.png"
            self.alternates = {"en": "/en/products/mug.html", "es": "/es/products/mug.html"}
            self.structured_data = structured("Product", name="Mug </script> deluxe")

        def render(self):
            return Text("Mug")

    @app.page("/drafts")
    class Drafts(Page):
        noindex = True

        def render(self):
            return Text("Drafts")

    @app.page("/account", auth="required")
    class Account(Page):
        def render(self):
            return Text("Account")

    @app.page("/orders/{order_id}")  # no paths=: not listed
    class Order(Page):
        order_id: int

        def render(self):
            return Text(str(self.order_id))

    return app


def head_of(html):
    return html[html.index("<head>") : html.index("</head>")]


def test_pages_get_canonical_urls_and_link_previews():
    client = TestClient(site())
    head = head_of(client.http.get("/").text)
    assert '<link rel="canonical" href="https://me.github.io/shop/">' in head
    assert '<meta property="og:description" content="Fine &quot;things&quot; &amp; more">' in head
    assert '<meta property="og:image" content="https://me.github.io/shop/assets/preview.png">' in head
    assert '<meta name="twitter:card" content="summary_large_image">' in head
    assert '<meta name="twitter:site" content="@shop">' in head and 'name="robots"' not in head

    head = head_of(client.http.get("/es/products/mug.html").text)
    assert '<meta property="og:title" content="Mug (es)">' in head and 'content="es"' in head
    assert '<meta property="og:image" content="https://cdn.example/mug.png">' in head
    assert '<link rel="alternate" hreflang="en" href="https://me.github.io/shop/en/products/mug.html">' in head
    data = re.search(r'<script type="application/ld\+json">(.*?)</script>', head).group(1)
    assert "</script> deluxe" not in data  # escaped so it cannot close the element
    assert json.loads(data) == {"@context": "https://schema.org", "@type": "Product", "name": "Mug </script> deluxe"}

    assert '<meta name="robots" content="noindex">' in head_of(client.http.get("/drafts").text)


def test_sitemap_and_robots_list_public_pages():
    client = TestClient(site())
    sitemap = client.http.get("/sitemap.xml")
    assert sitemap.headers["content-type"].startswith("application/xml")
    locs = re.findall(r"<loc>(.*?)</loc>", sitemap.text)
    assert locs == [
        "https://me.github.io/shop/",
        "https://me.github.io/shop/en/products/mug.html",
        "https://me.github.io/shop/es/products/mug.html",
    ]  # not the noindex, sign-in or unlisted parameter pages
    robots = client.http.get("/robots.txt").text
    assert robots == "User-agent: *\nDisallow: /admin\nAllow: /\nSitemap: https://me.github.io/shop/sitemap.xml\n"


def async_site():
    app = App(title="Shop")
    Seo(app, site_url="https://me.github.io/shop/")

    async def item_paths():  # the slugs a database query would bring back
        return [{"slug": "mug"}, {"slug": "plate"}]

    @app.page("/items/{slug}", paths=item_paths)
    class Item(Page):
        slug: str

        def render(self):
            return Text(self.slug)

    return app


def test_an_async_paths_lists_the_pages_in_the_sitemap():
    client = TestClient(async_site())
    locs = re.findall(r"<loc>(.*?)</loc>", client.http.get("/sitemap.xml").text)
    assert locs == [
        "https://me.github.io/shop/items/mug",
        "https://me.github.io/shop/items/plate",
    ]


def test_a_static_export_writes_the_pages_an_async_paths_lists(tmp_path):
    report = asyncio.run(export_site(async_site(), tmp_path))
    assert {"/items/mug", "/items/plate"} <= set(report.pages)
    assert "mug" in (tmp_path / "sitemap.xml").read_text("utf-8")


def test_a_static_export_writes_the_sitemap_and_robots(tmp_path):
    report = asyncio.run(export_site(site(), tmp_path))
    assert {"/sitemap.xml", "/robots.txt"} <= set(report.assets)
    assert "mug.html" in (tmp_path / "sitemap.xml").read_text("utf-8")
    assert (tmp_path / "robots.txt").read_text("utf-8").startswith("User-agent: *")


def test_pages_without_seo_or_an_image():
    app = App()

    @app.page("/")
    class Home(Page):
        def render(self):
            return Text("Home")

    assert "og:" not in TestClient(app).http.get("/").text  # no Seo: no tags
    Seo(app, site_url="https://x.example")
    head = head_of(TestClient(app).http.get("/").text)
    assert '<meta name="twitter:card" content="summary">' in head and "og:image" not in head
    with pytest.raises(ValueError, match="absolute URL"):
        Seo(App(), site_url="x.example")


def test_the_sitemap_is_made_once_a_minute_however_often_it_is_asked_for(monkeypatch):
    app = App()
    queries = []

    async def paths():
        queries.append(1)
        return [{"slug": f"p{len(queries)}"}]

    @app.page("/p/{slug}", paths=paths)
    class Product(Page):
        slug: str

        def render(self):
            return Text(self.slug)

    Seo(app, site_url="https://shop.example")
    client = TestClient(app).http
    first = client.get("/sitemap.xml")
    assert client.get("/sitemap.xml").text == first.text and len(queries) == 1
    assert first.headers["cache-control"] == "public, max-age=60"
    app.seo._sitemap = (app.seo._sitemap[0] - 61, app.seo._sitemap[1])
    assert "/p/p2" in client.get("/sitemap.xml").text


def news(**seo):
    app = App(title="News")
    Seo(app, site_url="https://news.example", **seo)

    @app.page("/news/{slug}", paths=[{"slug": "old"}, {"slug": "new"}, {"slug": "undated"}])
    class Item(Page):
        slug: str
        og_type = "article"

        def mount(self):
            self.published_time = {"old": date(2026, 3, 5), "new": datetime(2026, 12, 29, 9, 30)}.get(self.slug)
            if self.slug == "new":
                self.modified_time = datetime(2026, 12, 29, 9, 30, tzinfo=timezone(timedelta(hours=-3)))

        def render(self):
            return Text(self.slug)

    @app.page("/")
    class Home(Page):
        published_time = date(2026, 1, 1)  # only an article has one

        def render(self):
            return Text("Home")

    return app


def test_a_page_says_what_it_is_and_an_article_when_it_was_published():
    client = TestClient(news()).http
    head = head_of(client.get("/news/new").text)
    assert '<meta property="og:type" content="article">' in head
    assert '<meta property="article:published_time" content="2026-12-29">' in head  # no time zone: the day only
    assert '<meta property="article:modified_time" content="2026-12-29T09:30:00-03:00">' in head
    head = head_of(client.get("/news/old").text)
    assert 'published_time" content="2026-03-05"' in head and "modified_time" not in head
    assert "article:" not in head_of(client.get("/news/undated").text)
    head = head_of(client.get("/").text)
    assert '<meta property="og:type" content="website">' in head and "article:" not in head


async def changed_later(url):
    return changed(url)


def changed(url):
    return {"/": date(2026, 12, 1), "/news/new": datetime(2026, 12, 29, 9, 30, tzinfo=UTC)}.get(url)


@pytest.mark.parametrize("last_change", [changed, changed_later])
def test_the_sitemap_says_when_a_page_changed(last_change):
    sitemap = TestClient(news(last_change=last_change)).http.get("/sitemap.xml").text
    entries = re.findall(r"<url><loc>https://news\.example(.*?)</loc>(.*?)</url>", sitemap)
    assert dict(entries) == {
        "/": "<lastmod>2026-12-01</lastmod>",
        "/news/old": "",
        "/news/new": "<lastmod>2026-12-29T09:30:00+00:00</lastmod>",
        "/news/undated": "",
    }


def test_the_exported_sitemap_says_when_a_page_changed(tmp_path):
    asyncio.run(export_site(news(last_change=changed), tmp_path))
    assert "<lastmod>2026-12-01</lastmod>" in (tmp_path / "sitemap.xml").read_text("utf-8")


def test_without_last_change_the_sitemap_has_no_dates():
    assert "lastmod" not in TestClient(news()).http.get("/sitemap.xml").text
