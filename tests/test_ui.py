"""The web page is served locally, locked down, and never renders text as HTML."""

from types import SimpleNamespace

import pytest

from src.agent.facts import statement_facts
from src.api.app import create_app
from src.config import PROJECT_ROOT, Settings
from tests.test_api import FakeAnswerer, events, join, pdf_bytes

FRONTEND = PROJECT_ROOT / "frontend"


@pytest.fixture
def client(tmp_path):
    from fastapi.testclient import TestClient

    app = create_app(Settings(_env_file=None, data_dir=tmp_path), FakeAnswerer, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as built:
        join(built)
        yield built


@pytest.mark.parametrize("path, kind", [
    ("/", "text/html"), ("/static/app.js", "javascript"), ("/static/style.css", "text/css"),
])
def test_page_and_assets_are_served(client, path, kind):
    response = client.get(path)
    assert response.status_code == 200 and kind in response.headers["content-type"]


def test_only_this_servers_scripts_may_run(client):
    policy = client.get("/").headers["content-security-policy"]
    assert "default-src 'self'" in policy and "unsafe" not in policy


def test_document_text_is_never_inserted_as_html():
    """Answers and filenames come from untrusted PDFs and a language model."""
    script = (FRONTEND / "app.js").read_text(encoding="utf-8")
    for risky in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert risky not in script
    page = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert "http://" not in page and "https://" not in page  # nothing loaded from elsewhere


def test_sources_say_which_document_each_page_belongs_to(client):
    answer = events(client.post("/chat", json={"question": "what?"}))
    sources = dict(answer)["sources"]
    assert sources[0]["document_id"] == ""  # the stand-in's source has none


def test_statement_figures_keep_their_document():
    cell = {"row": "Goodwill", "column": "As at March 31, 2026", "value": "12,117",
            "number": "12117", "unit": "crore", "basis": "consolidated", "page": 285,
            "printed_page": 316, "reliable": 1, "section": "", "document_id": "abc"}
    assert statement_facts("What was goodwill?", [cell])[0].document_id == "abc"


def test_the_logo_is_served_and_shown(client):
    assert client.get("/static/logo.png").content.startswith(b"\x89PNG")
    assert "/static/logo.png" in client.get("/").text


def test_health_describes_the_engine_for_the_sidebar(client):
    health = client.get("/health").json()
    for key in ("model_version", "storage", "vector_store", "device"):
        assert key in health


def test_documents_report_their_pages_and_size(client):
    client.post("/documents", files={"file": ("a.pdf", pdf_bytes(pages=3), "application/pdf")})
    [listed] = client.get("/documents").json()
    assert listed["pages"] == 3 and listed["size_bytes"] > 0


def test_figures_can_be_highlighted_on_the_page_image(client):
    content = pdf_bytes(text="Revenue 1,78,650")
    document = client.post("/documents", files={"file": ("a.pdf", content, "application/pdf")})
    url = f"/documents/{document.json()['document_id']}/pages/1.png"
    plain, marked = client.get(url), client.get(url, params={"mark": "1,78,650"})
    assert marked.status_code == 200 and marked.content != plain.content
    assert client.get(url, params={"mark": "not on the page"}).content == plain.content
    assert client.get(url, params={"mark": "x" * 200}).status_code == 422


def test_statement_figures_are_listed_for_the_evidence_table():
    cells = [{"row": "Revenue from operations", "column": f"Year ended March 31, {year}",
              "value": value, "number": value.replace(",", ""), "unit": "crore",
              "basis": "consolidated", "page": 287, "printed_page": 318, "reliable": 1,
              "section": "", "document_id": "abc"}
             for year, value in (("2026", "1,78,650"), ("2025", "1,62,990"))]
    [fact] = statement_facts("How did revenue change?", cells)
    assert fact.figures == (
        ("Revenue from operations, fiscal 2026", "₹ 1,78,650 crore"),
        ("Revenue from operations, fiscal 2025", "₹ 1,62,990 crore"),
        ("Change", "+₹ 15,660 crore (9.61%)"))
