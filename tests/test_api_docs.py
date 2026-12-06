"""The Swagger UI page at ``/api/docs``: it loads its code from a CDN, so the browser checks every byte."""

import re

from rational import App
from rational.testing import TestClient


def test_the_api_docs_page_loads_swagger_only_if_its_bytes_are_the_expected_ones():
    page = TestClient(App()).http.get("/api/docs").text
    tags = re.findall(r"<(?:link|script)\b[^>]*cdn\.jsdelivr\.net[^>]*>", page)
    assert len(tags) == 2  # the stylesheet and the script
    for tag in tags:  # without a hash, whoever controls the CDN runs code next to the visitor's CSRF token
        assert re.search(r'integrity="sha384-[A-Za-z0-9+/]{64}"', tag) and 'crossorigin="anonymous"' in tag
