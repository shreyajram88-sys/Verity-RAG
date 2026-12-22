"""Separate conversations, remembered even after the PDFs they came from are deleted."""

import json
import sqlite3
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from src.agent.answer import Answer
from src.agent.verify import Evidence, Sentence
from src.api.app import create_app
from src.api.history import History
from src.api.jobs import JobStore
from src.config import Settings
from tests.test_api import FakeAnswerer, events, join, pdf_bytes


class Librarian(FakeAnswerer):
    """Answers from the first document it may use, unless told it has nothing."""

    def __init__(self):
        super().__init__()
        self.asked, self.knows = [], None

    def answer(self, question, documents=None):
        if "boom" in question:
            return super().answer(question, documents)
        self.asked.append((question, documents))
        allowed = documents or self.everything
        source = Evidence("E1", 1, None, "text", (self.knows if self.knows in allowed else allowed[0]))
        if "unknown" in question or (self.knows and self.knows not in allowed):
            return Answer(question, [], [source], True, "the report does not appear to say")
        return Answer(question, [Sentence("Yes [E1].", ("E1",))], [source], False)


@pytest.fixture
def client(tmp_path):
    answerer = Librarian()
    app = create_app(Settings(_env_file=None, data_dir=tmp_path), lambda: answerer,
                     start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as built:
        built.store, built.answerer = JobStore(tmp_path / "jobs.db"), answerer
        answerer.everything = []
        join(built)
        yield built


FILES = {name: pdf_bytes(text=name) for name in ("sipri.pdf", "infosys.pdf")}


def add(client, name="sipri.pdf"):
    response = client.post("/documents", files={"file": (name, FILES[name], "application/pdf")})
    document = response.json()["document_id"]
    client.store.update(document, status="ready")
    if document not in client.answerer.everything:
        client.answerer.everything.append(document)
    return document


def ask(client, question, chat=None, documents=None):
    reply = events(client.post("/chat", json={"question": question, "chat_id": chat,
                                              "document_ids": documents}))
    return dict(reply)


def test_each_chat_keeps_its_own_questions(client):
    add(client)
    first = ask(client, "one?")["saved"]["chat_id"]
    second = ask(client, "two?")["saved"]["chat_id"]
    assert first != second
    assert ask(client, "one more?", chat=first)["saved"]["chat_id"] == first

    listed = client.get("/chats").json()
    assert [(c["id"], c["title"], c["questions"]) for c in listed] == [
        (first, "one?", 2), (second, "two?", 1)]  # the latest used comes first
    opened = client.get(f"/chats/{first}").json()
    assert [e["question"] for e in opened["entries"]] == ["one?", "one more?"]
    entry = opened["entries"][0]
    assert entry["sentences"] and entry["sources"][0]["label"] == "E1" and not entry["abstained"]
    assert datetime.fromisoformat(entry["asked_at"]).utcoffset() is not None


def test_a_chat_remembers_which_pdfs_were_ticked(client):
    sipri, _ = add(client), add(client, "infosys.pdf")
    chat = ask(client, "one?", documents=[sipri])["saved"]["chat_id"]
    other = ask(client, "two?")["saved"]["chat_id"]
    assert client.get(f"/chats/{chat}").json()["selected"] == [sipri]
    assert client.get(f"/chats/{other}").json()["selected"] == []


def test_a_follow_up_tries_the_chats_own_pdf_first(client):
    sipri, infosys = add(client), add(client, "infosys.pdf")
    client.answerer.knows = infosys
    chat = ask(client, "one?")["saved"]["chat_id"]
    ask(client, "and then?", chat=chat)
    assert client.answerer.asked[-1] == ("and then?", [infosys])


def test_a_follow_up_about_another_pdf_is_still_answered(client):
    sipri, infosys = add(client), add(client, "infosys.pdf")
    client.answerer.knows = infosys
    chat = ask(client, "one?")["saved"]["chat_id"]
    client.answerer.knows = sipri
    reply = ask(client, "something else?", chat=chat)  # not in infosys, so all are searched
    assert reply["sources"][0]["document_id"] == sipri and "abstain" not in reply

    ask(client, "what does infosys say?", chat=chat)  # named, so no preference is imposed
    assert client.answerer.asked[-1] == ("what does infosys say?", None)


def test_a_new_chat_is_not_steered_by_other_chats(client):
    add(client), add(client, "infosys.pdf")
    ask(client, "one?")
    ask(client, "fresh?")
    assert client.answerer.asked[-1] == ("fresh?", None)


def test_ticked_pdfs_are_the_only_ones_used(client):
    sipri, infosys = add(client), add(client, "infosys.pdf")
    client.answerer.knows = infosys
    assert "abstain" in ask(client, "one?", documents=[sipri])
    assert client.answerer.asked == [("one?", [sipri])]


def test_history_outlives_the_pdf_and_new_questions_are_turned_away(client):
    sipri = add(client)
    chat = ask(client, "what?")["saved"]["chat_id"]
    client.delete(f"/documents/{sipri}")
    add(client, "infosys.pdf")

    [listed] = client.get("/chats").json()
    assert listed["documents"] == [{"document_id": sipri, "name": "sipri.pdf", "available": False}]
    assert client.get(f"/chats/{chat}").json()["entries"][0]["sentences"]

    asked = len(client.answerer.asked)
    for request in ({"chat": chat}, {"chat": chat, "documents": [sipri]}):
        reply = ask(client, "and now?", **request)
        message = reply["unavailable"]["message"]
        assert "sipri.pdf is no longer available" in message and "add it" in message
    assert len(client.answerer.asked) == asked  # the model was not asked

    # Naming a PDF that is here still works in the same chat.
    assert "saved" in ask(client, "what about infosys?", chat=chat)


def test_a_new_chat_naming_a_deleted_pdf_says_so_instead_of_not_found(client):
    sipri = add(client)
    ask(client, "what?")
    client.delete(f"/documents/{sipri}")
    client.answerer.everything = [add(client, "infosys.pdf")]
    client.answerer.knows = "nothing"
    assert "no longer available" in ask(client, "what does sipri say?")["unavailable"]["message"]
    assert "abstain" in ask(client, "what is the weather?")


def test_adding_the_same_file_again_brings_it_back(client):
    sipri = add(client)
    ask(client, "what?")
    client.delete(f"/documents/{sipri}")
    assert add(client) == sipri
    assert client.get("/chats").json()[0]["documents"][0]["available"] is True


def test_abstentions_are_saved_and_failures_are_not(client):
    add(client)
    ask(client, "unknown?")
    ask(client, "boom")
    [only] = client.get("/chats").json()
    assert only["title"] == "unknown?"
    assert client.get(f"/chats/{only['id']}").json()["entries"][0]["abstained"] is True


def test_chats_can_be_removed_one_at_a_time_or_all_at_once(client):
    add(client)
    chats = [ask(client, q)["saved"]["chat_id"] for q in ("a?", "b?", "c?")]
    assert client.delete(f"/chats/{chats[0]}").status_code == 204
    assert client.get(f"/chats/{chats[0]}").status_code == 404
    assert len(client.get("/chats").json()) == 2
    assert client.delete("/chats").status_code == 204
    assert client.get("/chats").json() == []


def test_questions_saved_before_chats_existed_each_become_a_chat(tmp_path):
    database = tmp_path / "history.db"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE history (id INTEGER PRIMARY KEY AUTOINCREMENT, asked_at TEXT NOT "
                   "NULL, question TEXT NOT NULL, documents TEXT NOT NULL, answer TEXT NOT NULL)")
        for question in ("old one?", "old two?"):
            db.execute("INSERT INTO history (asked_at, question, documents, answer) VALUES (?,?,?,?)",
                       ("2026-12-21T23:01:00+05:30", question,
                        json.dumps([{"document_id": "d", "name": "a.pdf"}]),
                        json.dumps({"sentences": [], "sources": [], "abstained": True, "message": "m"})))
    db.close()
    for _ in range(2):  # opening it again must not convert twice
        history = History(database)
    assert [c["title"] for c in history.chats()] == ["old two?", "old one?"]
    [entry] = history.chat(history.chats()[0]["id"])["entries"]
    assert entry["question"] == "old two?" and entry["asked_at"] == "2026-12-21T23:01:00+05:30"


def test_the_original_pdf_can_be_opened_at_a_page(client):
    document = add(client)
    response = client.get(f"/documents/{document}/file")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.content.startswith(b"%PDF-")
    assert client.get("/documents/nope/file").status_code == 404


def test_the_text_behind_an_answer_is_located_on_its_page(client):
    content = pdf_bytes(text="The danger of AI exceeds that of nuclear warheads.")
    reply = client.post("/documents", files={"file": ("talk.pdf", content, "application/pdf")})
    page = f"/documents/{reply.json()['document_id']}/pages/1"
    about = {"about": "AI is a bigger danger than nuclear warheads."}
    found = client.get(f"{page}/evidence", params=about).json()
    assert found["passages"] == ["The danger of AI exceeds that of nuclear warheads."]
    assert found["close"] and found["has_text"] and 0 < found["top"] < 0.2
    assert client.get(f"{page}.png", params=about).content != client.get(f"{page}.png").content
    nothing = client.get(f"{page}/evidence", params={"about": "Dividends doubled."}).json()
    assert nothing["passages"] == [] and nothing["top"] is None
    assert client.get(f"{page}/evidence", params={"about": "x" * 2000}).status_code == 422
