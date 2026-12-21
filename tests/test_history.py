"""Questions are remembered, even after the PDF they came from is deleted."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.api.jobs import JobStore
from src.config import Settings
from tests.test_api import FakeAnswerer, events, pdf_bytes


@pytest.fixture
def client(tmp_path):
    answerer = FakeAnswerer()
    app = create_app(Settings(_env_file=None, data_dir=tmp_path), lambda: answerer,
                     start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as built:
        built.store = JobStore(tmp_path / "jobs.db")
        yield built


CONTENT = pdf_bytes()


def add_ready(client, name="sipri.pdf"):
    response = client.post("/documents", files={"file": (name, CONTENT, "application/pdf")})
    document_id = response.json()["document_id"]
    client.store.update(document_id, status="ready")
    return document_id


def test_an_answer_is_saved_with_its_time_and_document(client):
    document = add_ready(client)
    reply = events(client.post("/chat", json={"question": "what?", "document_ids": [document]}))
    saved_id = dict(reply)["saved"]["id"]

    [listed] = client.get("/history").json()
    assert listed["id"] == saved_id and listed["question"] == "what?"
    assert listed["documents"] == [{"document_id": document, "name": "sipri.pdf",
                                    "available": True}]
    assert datetime.fromisoformat(listed["asked_at"]).utcoffset() is not None

    full = client.get(f"/history/{saved_id}").json()
    assert [s["text"] for s in full["sentences"]] == ["One [E1].", "Two [E1]."]
    assert full["sources"][0]["label"] == "E1" and full["abstained"] is False


def test_history_outlives_the_document_and_new_questions_are_turned_away(client):
    document = add_ready(client)
    client.post("/chat", json={"question": "what?", "document_ids": [document]})
    client.delete(f"/documents/{document}")

    [listed] = client.get("/history").json()
    assert listed["documents"][0]["available"] is False
    assert client.get(f"/history/{listed['id']}").json()["sentences"]

    reply = events(client.post("/chat", json={"question": "and now?", "document_ids": [document],
                                              "history_id": listed["id"]}))
    assert [name for name, _ in reply] == ["unavailable", "done"]
    message = reply[0][1]["message"]
    assert "sipri.pdf" in message and "no longer available" in message and "add it" in message
    assert len(client.get("/history").json()) == 1


def test_adding_the_same_file_again_brings_it_back(client):
    document = add_ready(client)
    client.post("/chat", json={"question": "what?", "document_ids": [document]})
    client.delete(f"/documents/{document}")
    assert add_ready(client) != ""
    assert client.get("/history").json()[0]["documents"][0]["available"] is True


def test_abstentions_are_saved_and_failures_are_not(client):
    add_ready(client)
    client.post("/chat", json={"question": "unknown?"})
    client.post("/chat", json={"question": "boom"})
    [only] = client.get("/history").json()
    assert only["question"] == "unknown?"
    assert client.get(f"/history/{only['id']}").json()["abstained"] is True


def test_history_can_be_removed_one_at_a_time_or_all_at_once(client):
    add_ready(client)
    for question in ("a?", "b?", "c?"):
        client.post("/chat", json={"question": question})
    newest = client.get("/history").json()[0]
    assert newest["question"] == "c?"
    assert client.delete(f"/history/{newest['id']}").status_code == 204
    assert len(client.get("/history").json()) == 2
    assert client.delete("/history").status_code == 204
    assert client.get("/history").json() == []
    assert client.get("/history/999").status_code == 404


def test_the_original_pdf_can_be_opened_at_a_page(client):
    document = add_ready(client)
    response = client.get(f"/documents/{document}/file")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.content.startswith(b"%PDF-")
    assert client.get("/documents/nope/file").status_code == 404
