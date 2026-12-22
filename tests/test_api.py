"""Upload, job queue and chat contracts. No models: the engine is a stand-in."""

import json
import threading
import time
from types import SimpleNamespace

import pymupdf
import pytest
from fastapi.testclient import TestClient

from src.agent.answer import Answer
from src.agent.llm import ModelUnavailable
from src.agent.verify import Evidence, Sentence
from src.api import worker
from src.api.app import create_app
from src.api.jobs import JobStore
from src.config import Settings
from src.ingestion.pipeline import IngestError


class FakeIndex:
    def __init__(self):
        self.added, self.deleted = {}, []

    def documents(self):
        return [{"document_id": d, "name": n, "chunks": 1} for d, n in self.added.items()]

    def add(self, folder, name):
        self.added[folder.name.split("-")[0]] = name

    def delete(self, document_id):
        self.deleted.append(document_id)
        self.added.pop(document_id, None)


class FakeAnswerer:
    def __init__(self):
        self.index = FakeIndex()
        self.release = threading.Event()
        self.release.set()

    def answer(self, question, documents=None):
        self.release.wait(5)
        if "boom" in question:
            raise ModelUnavailable("the local model did not respond; is Ollama running?")
        source = Evidence("E1", 3, 33, "text")
        if "unknown" in question:
            return Answer(question, [], [source], True, "the report does not appear to say")
        return Answer(question, [Sentence("One [E1].", ("E1",)), Sentence("Two [E1].", ("E1",))],
                      [source], False)


PASSWORD = "a long test password"


def join(client, name="tester"):
    """Create an account and stay logged in."""
    response = client.post("/account", json={"username": name, "password": PASSWORD})
    assert response.status_code == 201, response.text
    return response


def ask_for(client, question, chat=None, documents=None):
    return events(client.post("/chat", json={"question": question, "chat_id": chat,
                                             "document_ids": documents}))


def pdf_bytes(pages=1, text="hello"):
    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page().insert_text((50, 50), text)
    return doc.tobytes()


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path, max_upload_mb=1, max_queued=2,
                    max_chat_queue=1, max_pages=5)


@pytest.fixture
def answerer():
    return FakeAnswerer()


@pytest.fixture
def client(settings, answerer):
    app = create_app(settings, lambda: answerer, start_worker=False, poll_seconds=0.05)
    with TestClient(app, base_url="http://127.0.0.1") as built:
        join(built)
        yield built


def upload(client, content, name="report.pdf"):
    return client.post("/documents", files={"file": (name, content, "application/pdf")})


def events(response):
    blocks = [b for b in response.text.split("\n\n") if b]
    return [(b.split("\n")[0].removeprefix("event: "),
             json.loads(b.split("\n")[1].removeprefix("data: "))) for b in blocks]


def wait_for(check, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def test_upload_is_queued_and_duplicates_are_recognised(client, settings):
    content = pdf_bytes()
    first = upload(client, content, "..\\..\\evil name.pdf")
    assert first.status_code == 202
    body = first.json()
    assert body["status"] == "queued" and body["name"] == "evil name.pdf"
    assert [p.name for p in settings.uploads_dir.iterdir()] == [f"{body['document_id']}.pdf"]

    again = upload(client, content, "report.pdf")
    assert again.status_code == 200 and again.json()["document_id"] == body["document_id"]


@pytest.mark.parametrize("content, status", [
    (b"not a pdf", 415),
    (b"%PDF-1.7\ngarbage", 422),
    (b"%PDF-" + b"0" * (2 * 1024 * 1024), 413),
])
def test_bad_uploads_are_refused_and_leave_nothing(client, settings, content, status):
    assert upload(client, content).status_code == status
    assert not list(settings.uploads_dir.glob("*"))


def test_too_many_pages_is_refused(client):
    assert upload(client, pdf_bytes(pages=6)).status_code == 422


def test_a_full_queue_answers_429(client):
    assert [upload(client, pdf_bytes(text=t)).status_code for t in "abc"] == [202, 202, 429]


def test_requests_from_other_sites_are_refused(client):
    response = client.post("/chat", json={"question": "hi"},
                           headers={"origin": "https://evil.example"})
    assert response.status_code == 403
    assert client.get("/health", headers={"host": "evil.example"}).status_code == 400


def test_a_parsed_document_is_indexed_and_becomes_ready(client, settings, answerer):
    document_id = upload(client, pdf_bytes()).json()["document_id"]
    store = JobStore(settings.data_dir / "jobs.db")
    worker.process_one(store, settings, ingest=lambda path, root, progress: SimpleNamespace(
        folder=root / f"{document_id}-v1", failed_pages=[], pages=1))
    assert wait_for(lambda: client.get(f"/documents/{document_id}").json()["status"] == "ready")
    assert answerer.index.added == {document_id: "report.pdf"}

    extracted = settings.processed_dir / f"{document_id}-v1"
    extracted.mkdir(parents=True)
    (extracted / "chunks.jsonl").write_text("the document's text", encoding="utf-8")
    assert client.delete(f"/documents/{document_id}").status_code == 204
    assert not extracted.exists()
    assert answerer.index.deleted == [document_id]
    assert client.get(f"/documents/{document_id}").status_code == 404


def test_chat_streams_each_verified_sentence_then_sources(client):
    response = client.post("/chat", json={"question": "what?"})
    assert response.headers["content-type"].startswith("text/event-stream")
    names = [name for name, _ in events(response)]
    assert names == ["sentence", "sentence", "sources", "saved", "done"]
    assert events(response)[2][1] == [
        {"label": "E1", "page": 3, "printed_page": 33, "document_id": "", "figures": []}]


def test_chat_reports_abstention_and_model_failure(client):
    abstained = events(client.post("/chat", json={"question": "unknown?"}))
    assert [n for n, _ in abstained] == ["abstain", "sources", "saved", "done"]
    failed = events(client.post("/chat", json={"question": "boom"}))
    assert failed[0][0] == "error" and "Ollama" in failed[0][1]["message"]


@pytest.mark.parametrize("payload", [
    {"question": ""}, {"question": "   "}, {"question": "x" * 501}, {},
])
def test_chat_rejects_bad_questions(client, payload):
    assert client.post("/chat", json=payload).status_code == 422


def test_too_many_waiting_questions_answer_429(client, answerer):
    answerer.release.clear()
    first = threading.Thread(target=lambda: client.post("/chat", json={"question": "a"}))
    first.start()
    time.sleep(0.3)
    try:
        assert client.post("/chat", json={"question": "b"}).status_code == 429
    finally:
        answerer.release.set()
        first.join()


def test_a_job_interrupted_by_a_crash_is_run_again(settings, tmp_path):
    store = JobStore(tmp_path / "jobs.db")
    store.create("abc", "r.pdf", tmp_path / "r.pdf")
    assert store.claim().document_id == "abc"  # then the worker dies
    assert store.claim() is None
    store.requeue_interrupted()
    assert store.claim().document_id == "abc"


def test_a_failing_job_is_retried_then_given_up(settings, tmp_path):
    store = JobStore(settings.data_dir / "jobs.db")
    store.create("abc", "r.pdf", tmp_path / "r.pdf")

    def explode(*args, **kwargs):
        raise RuntimeError("out of memory")

    for expected in ("queued", "queued", "failed"):
        worker.process_one(store, settings, ingest=explode)
        assert store.get("abc").status == expected


def test_an_unreadable_file_is_not_retried(settings, tmp_path):
    store = JobStore(settings.data_dir / "jobs.db")
    store.create("abc", "r.pdf", tmp_path / "r.pdf")

    def refuse(*args, **kwargs):
        raise IngestError("the PDF is encrypted")

    worker.process_one(store, settings, ingest=refuse)
    job = store.get("abc")
    assert (job.status, job.error) == ("failed", "the PDF is encrypted")


def test_page_images_are_served_for_known_documents_only(client):
    document_id = upload(client, pdf_bytes()).json()["document_id"]
    image = client.get(f"/documents/{document_id}/pages/1.png")
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    assert client.get(f"/documents/{document_id}/pages/9.png").status_code == 404
    assert client.get("/documents/..%2F..%2Fsecret/pages/1.png").status_code == 404
