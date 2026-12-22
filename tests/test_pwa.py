"""Verity as an installable app: its files, and what the service worker may keep."""

import io
import re
from html.parser import HTMLParser

import pytest
from PIL import Image

from src.config import PROJECT_ROOT
from tests.test_api import answerer, client, settings  # noqa: F401  (fixtures)

FRONTEND = PROJECT_ROOT / "frontend"


@pytest.mark.parametrize("path, kind", [
    ("/manifest.json", "application/manifest+json"),
    ("/sw.js", "application/javascript"),
    ("/icon-192.png", "image/png"),
    ("/icon-512.png", "image/png"),
    ("/icon-maskable-512.png", "image/png"),
    ("/apple-touch-icon.png", "image/png"),
])
def test_app_files_are_served_from_the_root(client, path, kind):  # noqa: F811
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == kind


def test_the_service_worker_covers_the_site_and_is_always_rechecked(client):  # noqa: F811
    headers = client.get("/sw.js").headers
    assert headers["service-worker-allowed"] == "/"
    assert headers["cache-control"] == "no-cache"


def test_manifest_describes_an_installable_app(client):  # noqa: F811
    manifest = client.get("/manifest.json").json()
    assert manifest["name"] == "Verity RAG — Financial & Technical Document QA"
    assert manifest["short_name"] == "Verity RAG"
    assert (manifest["start_url"], manifest["display"]) == ("/", "standalone")
    assert manifest["background_color"] == manifest["theme_color"] == "#0F1111"
    for icon in manifest["icons"]:
        image = Image.open(io.BytesIO(client.get(icon["src"]).content))
        assert "x".join(map(str, image.size)) == icon["sizes"]
    assert {(i["sizes"], i["purpose"]) for i in manifest["icons"]} == {
        ("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")}


def test_the_page_links_its_app_files_and_preview_text(client):  # noqa: F811
    tags = []

    class Head(HTMLParser):
        def handle_starttag(self, tag, attrs):
            tags.append((tag, dict(attrs)))

    Head().feed(client.get("/").text)
    metas = {a.get("name") or a.get("property"): a.get("content") for t, a in tags if t == "meta"}
    links = {a["rel"]: a["href"] for t, a in tags if t == "link"}
    assert links["manifest"] == "/manifest.json"
    assert links["apple-touch-icon"] == "/apple-touch-icon.png"
    assert metas["theme-color"] == "#0F1111"
    assert metas["mobile-web-app-capable"] == "yes"
    assert metas["og:title"] and metas["og:description"]


def test_the_saved_shell_lists_only_real_page_files(client):  # noqa: F811
    source = (FRONTEND / "sw.js").read_text(encoding="utf-8")
    shell = re.findall(r'"(/[^"]*)"', re.search(r"const SHELL = \[(.*?)\]", source, re.S)[1])
    assert {"/", "/static/app.js", "/static/style.css"} <= set(shell)
    for path in shell:
        assert client.get(path).status_code == 200, path
        assert not path.startswith(("/chat", "/documents", "/health"))
