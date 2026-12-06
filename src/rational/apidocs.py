"""Interactive API documentation (Swagger UI) for ``@remote`` services.

FastAPI's stock page cannot add the CSRF header Rational requires for cookie-authenticated
calls, so "Try it out" would fail for signed-in users. This page injects the current
session's token into every request it sends.
"""

from __future__ import annotations

from .document import json_for_script
from .rendering.html import escape_attr, escape_text

SWAGGER_UI_VERSION = "5.17.14"
_CDN = f"https://cdn.jsdelivr.net/npm/swagger-ui-dist@{SWAGGER_UI_VERSION}"
# The browser runs the CDN's files only if they hash to these, the same from jsdelivr and unpkg. A new
# SWAGGER_UI_VERSION needs new hashes: openssl dgst -sha384 -binary FILE | openssl base64 -A
_CSS_HASH = "sha384-wxLW6kwyHktdDGr6Pv1zgm/VGJh99lfUbzSn6HNHBENZlCN7W602k9VkGdxuFvPn"
_JS_HASH = "sha384-wmyclcVGX/WhUkdkATwhaK1X1JtiNrr2EoYJ+diV3vj4v6OC5yCeSu+yW13SYJep"


def swagger_html(*, title: str, openapi_url: str, csrf: str | None) -> str:
    """The Swagger UI page for the OpenAPI document at ``openapi_url``; its requests carry the ``csrf`` token."""
    config = json_for_script({"url": openapi_url, "csrf": csrf or ""})
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape_text(title)} · API</title><link rel="icon" href="data:,">
<link rel="stylesheet" href="{escape_attr(_CDN)}/swagger-ui.css" integrity="{_CSS_HASH}" crossorigin="anonymous">
</head><body><div id="swagger-ui"></div>
<script type="application/json" id="rw-api-config">{config}</script>
<script src="{escape_attr(_CDN)}/swagger-ui-bundle.js" integrity="{_JS_HASH}" crossorigin="anonymous"></script>
<script>
  const config = JSON.parse(document.getElementById("rw-api-config").textContent);
  window.ui = SwaggerUIBundle({{
    url: config.url,
    dom_id: "#swagger-ui",
    deepLinking: true,
    tryItOutEnabled: true,
    // Requests from this page carry your session cookie, so they also need its CSRF token.
    requestInterceptor: (request) => {{
      request.headers["X-RW-CSRF"] = config.csrf;  // even empty: calls with cookies must carry it
      return request;
    }},
  }});
</script></body></html>"""
