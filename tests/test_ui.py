"""The web page is served locally, locked down, and never renders text as HTML."""

from types import SimpleNamespace

import pytest

from src.agent.facts import statement_facts
from src.api.app import create_app
from src.config import PROJECT_ROOT, Settings
from tests.test_api import FakeAnswerer, events

FRONTEND = PROJECT_ROOT / "frontend"


@pytest.fixture
def client(tmp_path):
    from fastapi.testclient import TestClient

    app = create_app(Settings(_env_file=None, data_dir=tmp_path), FakeAnswerer, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as built:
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
