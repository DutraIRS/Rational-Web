"""Progressive web apps: the manifest, the service worker and its offline page."""

import asyncio
import json
import re

import pytest
from starlette.testclient import TestClient as StarletteClient

from rational import App, Page, Text
from rational.export import export_site
from rational.i18n import I18n
from rational.pwa import Icon, Pwa
from rational.testing import TestClient


def make_app(**pwa_options):
    app = App(title="Notes", **pwa_options.pop("app", {}))
    Pwa(app, **pwa_options)

    @app.page("/")
    class Home(Page):
        def render(self):
            return Text("Home")

    return app


def worker_config(text):
    match = re.match(r"self\.RW_PWA = (\{.*?\});\n", text)
    assert match, text[:200]
    return json.loads(match.group(1))


def test_the_manifest_describes_the_app_with_urls_relative_to_it():
    icons = [Icon("/static/icon-192.png", "192x192"), Icon("/static/mask.png", "512x512", purpose="maskable")]
    client = TestClient(make_app(icons=icons, short_name="N", description="My notes", start_url="/inbox"))
    res = client.http.get("/manifest.webmanifest")
    assert res.headers["content-type"] == "application/manifest+json"
    assert res.json() == {
        "name": "Notes",
        "short_name": "N",
        "description": "My notes",
        "lang": "en",
        "start_url": "./inbox",
        "scope": "./",
        "display": "standalone",
        "theme_color": "#f8fafc",  # the theme's background
        "background_color": "#f8fafc",
        "icons": [
            {"src": "./static/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "./static/mask.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }


def test_every_page_links_the_manifest_and_registers_the_worker():
    page = TestClient(make_app()).open("/")
    assert '<link rel="manifest" href="/manifest.webmanifest">' in page.html
    (script,) = [s for s in page.dom.find_all("script") if s.get("data-sw")]
    assert script.get("data-sw") == "/sw.js" and script.get("src").startswith("/_rational/pwa.js?v=")
    # the theme follows the visitor's light or dark mode, and so does the title bar
    assert '<meta name="theme-color" media="(prefers-color-scheme: light)" content="#f8fafc">' in page.html
    assert '<meta name="theme-color" media="(prefers-color-scheme: dark)" content="#0b1020">' in page.html


def test_a_chosen_theme_color_is_the_only_one():
    page = TestClient(make_app(theme_color="#3366ff")).open("/")
    assert page.html.count('name="theme-color"') == 1 and 'content="#3366ff"' in page.html
    dark = TestClient(make_app(app={"theme_mode": "dark"})).open("/")
    assert dark.html.count('name="theme-color"') == 1 and 'content="#0b1020"' in dark.html


def test_under_a_root_path_the_links_carry_it():
    client = StarletteClient(make_app(), root_path="/notes")
    html = client.get("/", headers={"accept": "text/html"}).text
    assert 'href="/notes/manifest.webmanifest"' in html and 'data-sw="/notes/sw.js"' in html
    assert worker_config(client.get("/sw.js").text)["offline"] == "./_rational/offline.html"


def test_with_csp_the_registration_script_has_the_pages_nonce():
    res = TestClient(make_app(app={"csp": True})).http.get("/", headers={"accept": "text/html"})
    nonce = re.search(r"'nonce-([^']+)'", res.headers["content-security-policy"]).group(1)
    assert re.search(rf'<script src="/_rational/pwa\.js\?v=\w+" data-sw="/sw\.js" defer nonce="{nonce}">', res.text)


def test_the_worker_keeps_only_the_offline_page_its_stylesheet_and_what_is_listed():
    app = make_app(precache=["/static/offline.svg?v=2"])
    res = TestClient(app).http.get("/sw.js")
    assert res.headers["cache-control"] == "no-cache"  # so a new version is found on the next visit
    assert res.headers["content-type"].startswith("text/javascript")
    config = worker_config(res.text)
    assert config["offline"] == "./_rational/offline.html"
    assert config["precache"] == ["." + app.theme_href, "./static/offline.svg?v=2"]
    assert re.fullmatch(r"[0-9a-f]{10}", config["cache"])
    other = worker_config(TestClient(make_app()).http.get("/sw.js").text)
    assert other["cache"] != config["cache"]  # another list, another cache: the old files go


def test_the_offline_page_is_in_the_visitors_language():
    app = make_app(app={"i18n": I18n({"en": {}, "pt": {"rw.pwa.offline": "Sem ligação", "rw.pwa.retry": "Tentar"}})})
    client = TestClient(app)
    english = client.http.get("/_rational/offline.html")
    assert english.status_code == 200 and "You are offline" in english.text and "Try again" in english.text
    assert english.headers["cache-control"] == "no-cache"
    portuguese = client.http.get("/_rational/offline.html", headers={"accept-language": "pt"})
    assert "Sem ligação" in portuguese.text and 'lang="pt"' in portuguese.text
    assert '<a href="">Tentar</a>' in portuguese.text


def test_the_registration_script_is_cached_for_good():
    client = TestClient(make_app())
    src = re.search(r'src="(/_rational/pwa\.js\?v=[^"]+)"', client.open("/").html).group(1)
    res = client.http.get(src)
    assert "immutable" in res.headers["cache-control"] and "serviceWorker" in res.text


def test_urls_on_other_sites_are_refused():
    with pytest.raises(ValueError, match="a path on this site"):
        Pwa(App(), icons=[Icon("https://cdn.example/icon.png")])
    with pytest.raises(ValueError, match="a path on this site"):
        Pwa(App(), start_url="//elsewhere.example/")


def test_a_static_export_writes_the_manifest_worker_and_offline_page(tmp_path):
    report = asyncio.run(export_site(make_app(), tmp_path, base_path="/site"))
    for path in ("manifest.webmanifest", "sw.js", "_rational/pwa.js", "_rational/offline.html"):
        assert (tmp_path / path).is_file(), path
    assert "/_rational/offline.html" in report.assets
    home = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert 'href="/site/manifest.webmanifest"' in home and 'data-sw="/site/sw.js"' in home
    assert json.loads((tmp_path / "manifest.webmanifest").read_text(encoding="utf-8"))["start_url"] == "./"
