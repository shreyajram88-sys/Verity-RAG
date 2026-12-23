"""Accounts: signing up and in, and keeping each person's PDFs and chats to themselves."""

import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from src.agent.answer import Answerer
from src.api.accounts import MAX_FAILURES, AccountError, Accounts
from src.api.app import create_app
from src.api.history import History
from src.api.jobs import JobStore
from src.api.library import Shelf
from src.config import Settings
from src.retriever.index import Hit
from tests.test_api import PASSWORD, FakeIndex, ask_for, events, join, pdf_bytes, upload

OTHER = "another long password"


@pytest.fixture
def accounts(tmp_path):
    return Accounts(tmp_path / "accounts.db")


# ---- the accounts themselves ----

def test_passwords_codes_and_sessions_are_never_stored_readably(accounts):
    user, code = accounts.sign_up("Asha", PASSWORD)
    token = accounts.start_session(user.id)
    stored = accounts.database.read_bytes()
    for secret in (PASSWORD, code, code.replace("-", ""), token):
        assert secret.encode() not in stored
    again, _ = accounts.sign_up("Ravi", PASSWORD)
    with sqlite3.connect(accounts.database) as db:
        hashes = [h for (h,) in db.execute("SELECT password FROM users")]
    db.close()
    assert hashes[0] != hashes[1]  # the same password looks different for each person


def test_logging_in_needs_the_right_password(accounts):
    user, _ = accounts.sign_up("Asha", PASSWORD)
    assert accounts.log_in("asha", PASSWORD) == user  # capitals in the name do not matter
    for name, password in (("Asha", "wrong password"), ("Nobody", PASSWORD)):
        with pytest.raises(AccountError) as refused:
            accounts.log_in(name, password)
        assert str(refused.value) == "That username and password don't match."  # says no more


@pytest.mark.parametrize("name, password", [
    ("ab", PASSWORD), ("a b c", PASSWORD), ("x" * 31, PASSWORD), ("<b>hi</b>", PASSWORD),
    ("Asha", "short"), ("Asha", "x" * 200), ("ashajayaram", "AshaJayaram"), ("Asha", "aaaaaaaaaaaa"),
])
def test_weak_or_odd_details_are_refused(accounts, name, password):
    with pytest.raises(AccountError):
        accounts.sign_up(name, password)
    assert accounts.first() is None


def test_a_username_is_used_once(accounts):
    accounts.sign_up("Asha", PASSWORD)
    with pytest.raises(AccountError, match="taken"):
        accounts.sign_up("ASHA", OTHER)


def test_guessing_is_slowed_down(accounts):
    accounts.sign_up("Asha", PASSWORD)
    for _ in range(MAX_FAILURES):
        with pytest.raises(AccountError):
            accounts.log_in("Asha", "wrong password")
    with pytest.raises(AccountError, match="Too many") as refused:
        accounts.log_in("asha", PASSWORD)  # even the right one has to wait
    assert refused.value.status == 429
    accounts.sign_up("Ravi", OTHER)
    accounts.log_in("Ravi", OTHER)  # other people are not held up
    accounts.clock = lambda: time.time() + 61
    accounts.log_in("Asha", PASSWORD)


def test_a_session_ends_on_log_out_or_after_a_month(accounts):
    user, _ = accounts.sign_up("Asha", PASSWORD)
    first, second = accounts.start_session(user.id), accounts.start_session(user.id)
    accounts.end_session(first)
    assert accounts.who(first) is None and accounts.who(second) == user
    assert accounts.who("made up") is None and accounts.who("") is None
    accounts.clock = lambda: time.time() + 31 * 86400
    assert accounts.who(second) is None


def test_changing_the_password_logs_out_everywhere(accounts):
    user, _ = accounts.sign_up("Asha", PASSWORD)
    token = accounts.start_session(user.id)
    with pytest.raises(AccountError):
        accounts.change_password(user, "wrong password", OTHER)
    assert accounts.who(token) == user
    accounts.change_password(user, PASSWORD, OTHER)
    assert accounts.who(token) is None
    accounts.log_in("Asha", OTHER)
    with pytest.raises(AccountError):
        accounts.log_in("Asha", PASSWORD)


def test_a_recovery_code_sets_a_new_password_once(accounts):
    user, code = accounts.sign_up("Asha", PASSWORD)
    token = accounts.start_session(user.id)
    with pytest.raises(AccountError):
        accounts.recover("Asha", "AAAA-AAAA-AAAA-AAAA", OTHER)
    _, fresh = accounts.recover("asha", f" {code.lower()} ", OTHER)
    assert accounts.who(token) is None and accounts.log_in("Asha", OTHER)
    with pytest.raises(AccountError):
        accounts.recover("Asha", code, PASSWORD)  # used up
    accounts.recover("Asha", fresh, PASSWORD)


def test_a_weak_new_password_does_not_use_up_the_code(accounts):
    _, code = accounts.sign_up("Asha", PASSWORD)
    with pytest.raises(AccountError, match="10"):
        accounts.recover("Asha", code, "short")
    accounts.recover("Asha", code, OTHER)


# ---- through the app ----

class RealSearch(FakeIndex):
    """An index holding one passage per PDF, for the real answering code."""

    def __init__(self):
        super().__init__()
        self.searched = []

    def documents(self):
        return [{"document_id": d, "name": n, "chunks": 1} for d, n in self.added.items()]

    def search(self, query, mode="hybrid", limit=10, documents=None, prefer_statements=True):
        live = [d for d in self.added if documents is None or d in documents]
        self.searched.append(live)
        return [Hit("c", d, 1, None, "text", "", "", f"secret of {d}", 1.0) for d in live][:limit]

    def cells(self, documents=None):
        return [{"document_id": d} for d in self.added if documents is None or d in documents]

    statement_cells = all_cells = lambda self, documents=None: []

    def page_cells(self, pages):
        return []

    def subject(self, documents=None):
        return None


@pytest.fixture
def world(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path)
    index, prompts = RealSearch(), []

    def model(system, user):
        prompts.append(user)
        return "It is written there [E1]."

    app = create_app(settings, lambda: Answerer(index, model), start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as asha:
        ravi = TestClient(app, base_url="http://127.0.0.1")
        asha.app_, asha.index, asha.prompts, asha.settings = app, index, prompts, settings
        yield asha, ravi


def add(world_owner, client, name, text):
    document = upload(client, pdf_bytes(text=text), name).json()["document_id"]
    JobStore(world_owner.settings.data_dir / "jobs.db").update(document, status="ready")
    world_owner.index.added.setdefault(document, name)
    return document


def test_everything_private_needs_a_login(world):
    asha, _ = world
    for method, path in (("GET", "/documents"), ("POST", "/documents"), ("GET", "/documents/x"),
                         ("DELETE", "/documents/x"), ("GET", "/documents/x/file"),
                         ("GET", "/documents/x/pages/1.png"), ("GET", "/documents/x/pages/1/evidence"),
                         ("GET", "/chats"), ("GET", "/chats/1"), ("DELETE", "/chats"),
                         ("DELETE", "/chats/1"), ("POST", "/chat"), ("POST", "/account/password"),
                         ("POST", "/account/delete"), ("POST", "/account/sign-ups")):
        assert asha.request(method, path).status_code == 401, (method, path)
    # New routes are private unless listed, so a forgotten one cannot leak.
    assert asha.get("/something-new").status_code == 401
    assert asha.get("/").status_code == 200 and asha.get("/sw.js").status_code == 200
    assert "storage" not in asha.get("/health").json()


def test_signing_up_logs_in_with_a_protected_cookie(world):
    asha, _ = world
    assert asha.get("/account").json() == {"username": None, "first": True, "invite": None,
                                           "owner": False, "open": False, "can_add": False}
    made = join(asha, "Asha")
    cookie = made.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    assert len(made.json()["recovery_code"]) >= 19
    assert asha.get("/account").json() == {"username": "Asha", "first": False, "invite": None,
                                           "owner": True, "open": False, "can_add": True}
    listed = asha.get("/documents")
    assert listed.status_code == 200 and listed.headers["cache-control"] == "no-store"

    old = dict(asha.cookies)
    assert asha.post("/account/logout").status_code == 204
    assert asha.get("/documents").status_code == 401
    asha.cookies.update(old)  # a copied cookie is no use after logging out
    assert asha.get("/documents").status_code == 401


def test_log_in_change_and_recover_over_http(world):
    asha, ravi = world
    code = join(asha, "Asha").json()["recovery_code"]
    wrong = ravi.post("/account/login", json={"username": "Asha", "password": "wrong password"})
    assert wrong.status_code == 400 and "don't match" in wrong.json()["detail"]
    assert ravi.post("/account/login", json={"username": "Asha", "password": PASSWORD}).is_success

    changed = asha.post("/account/password", json={"current": PASSWORD, "new": OTHER})
    assert changed.is_success and asha.get("/documents").status_code == 200  # still logged in here
    assert ravi.get("/documents").status_code == 401  # but not elsewhere

    back = ravi.post("/account/recover", json={"username": "Asha", "code": code, "password": PASSWORD})
    assert back.is_success and back.json()["recovery_code"] != code
    assert ravi.get("/documents").status_code == 200
    assert asha.get("/documents").status_code == 401


def test_another_site_cannot_log_someone_in(world):
    asha, _ = world
    reply = asha.post("/account/login", json={"username": "a", "password": "b"},
                      headers={"origin": "https://evil.example"})
    assert reply.status_code == 403


def test_people_cannot_see_open_or_delete_each_others_pdfs(world):
    asha, ravi = world
    join(asha, "Asha"), join(ravi, "Ravi")
    mine = add(asha, asha, "salary.pdf", "salary")
    assert [d["name"] for d in asha.get("/documents").json()] == ["salary.pdf"]
    assert ravi.get("/documents").json() == []
    for path in ("", "/file", "/pages/1.png", "/pages/1/evidence"):
        assert asha.get(f"/documents/{mine}{path}").status_code == 200
        assert ravi.get(f"/documents/{mine}{path}").status_code == 404
    assert ravi.delete(f"/documents/{mine}").status_code == 404
    assert asha.get(f"/documents/{mine}").status_code == 200


def test_people_cannot_see_continue_or_delete_each_others_chats(world):
    asha, ravi = world
    join(asha, "Asha"), join(ravi, "Ravi")
    add(asha, asha, "salary.pdf", "salary")
    chat = dict(ask_for(asha, "What is my salary?"))["saved"]["chat_id"]
    assert ravi.get("/chats").json() == [] and ravi.get(f"/chats/{chat}").status_code == 404
    ravi.delete(f"/chats/{chat}")
    ravi.delete("/chats")
    assert len(asha.get("/chats").json()) == 1

    add(asha, ravi, "news.pdf", "news")
    theirs = dict(ask_for(ravi, "And then?", chat=chat))["saved"]["chat_id"]
    assert theirs != chat  # it starts a chat of their own
    assert len(asha.get(f"/chats/{chat}").json()["entries"]) == 1


def test_answers_use_only_the_askers_own_pdfs(world):
    asha, ravi = world
    join(asha, "Asha"), join(ravi, "Ravi")
    salary = add(asha, asha, "salary.pdf", "salary")
    news = add(asha, ravi, "news.pdf", "news")

    reply = dict(ask_for(ravi, "What does the salary file say?"))
    assert {s["document_id"] for s in reply["sources"]} == {news}
    # Ticking an id by hand does not help, and its name is not given away.
    refused = dict(ask_for(ravi, "And this one?", documents=[salary]))
    assert "unavailable" in refused and "salary" not in str(refused)
    assert all(salary not in searched for searched in asha.index.searched)
    assert not any(salary in prompt or "salary.pdf" in prompt for prompt in asha.prompts)

    asha.index.searched.clear()
    nobody = TestClient(asha.app_, base_url="http://127.0.0.1")
    join(nobody, "Newcomer")
    assert "abstain" in dict(ask_for(nobody, "What is there?"))
    assert not any(asha.index.searched)


def test_a_pdf_two_people_added_stays_until_both_delete_it(world):
    asha, ravi = world
    join(asha, "Asha"), join(ravi, "Ravi")
    content = pdf_bytes(text="same")
    first = upload(asha, content, "my private name.pdf").json()["document_id"]
    JobStore(asha.settings.data_dir / "jobs.db").update(first, status="ready")
    assert upload(ravi, content, "report.pdf").json()["document_id"] == first
    assert [d["name"] for d in ravi.get("/documents").json()] == ["report.pdf"]

    assert asha.delete(f"/documents/{first}").status_code == 204
    assert asha.get("/documents").json() == []
    assert ravi.get(f"/documents/{first}/file").status_code == 200
    assert asha.index.deleted == []
    assert ravi.delete(f"/documents/{first}").status_code == 204
    assert asha.index.deleted == [first]
    assert not list(asha.settings.uploads_dir.glob("*.pdf"))


def test_pdfs_from_before_accounts_are_shared_and_old_chats_go_to_the_first(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path)
    (tmp_path / "old.pdf").write_bytes(pdf_bytes())
    JobStore(tmp_path / "jobs.db").create("old", "old.pdf", tmp_path / "old.pdf", status="ready")
    History(tmp_path / "history.db").add("old question?", [], {"sentences": [], "sources": [],
                                                              "abstained": True, "message": "m"})
    index = RealSearch()
    index.added = {"old": "old.pdf"}
    app = create_app(settings, lambda: Answerer(index, lambda *_: "It is written there [E1]."),
                     start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as first:
        second = TestClient(app, base_url="http://127.0.0.1")
        join(first, "Asha"), join(second, "Ravi")
        assert [c["title"] for c in first.get("/chats").json()] == ["old question?"]
        assert second.get("/chats").json() == []
        for client, may_delete in ((first, True), (second, False)):
            [listed] = client.get("/documents").json()
            assert (listed["name"], listed["shared"], listed["can_delete"]) == (
                "old.pdf", True, may_delete)
            assert client.get("/documents/old/file").status_code == 200
            assert dict(ask_for(client, "What is there?"))["sources"][0]["document_id"] == "old"

        # A visitor cannot take it away from everyone; the first account can.
        refused = second.delete("/documents/old")
        assert refused.status_code == 403 and "shared" in refused.json()["detail"]
        assert first.get("/documents/old").status_code == 200
        assert first.delete("/documents/old").status_code == 204
        assert second.get("/documents").json() == []


def test_people_find_their_own_pdfs_beside_the_shared_ones_when_they_return(world):
    asha, ravi = world
    join(asha, "Asha"), join(ravi, "Ravi")
    reply = asha.post("/documents?shared=true", files={
        "file": ("welcome.pdf", pdf_bytes(text="welcome"), "application/pdf")})
    assert reply.status_code == 202
    add(asha, ravi, "news.pdf", "news")
    ravi.post("/account/logout")
    ravi.post("/account/login", json={"username": "Ravi", "password": PASSWORD})
    assert {d["name"]: d["can_delete"] for d in ravi.get("/documents").json()} == {
        "welcome.pdf": False, "news.pdf": True}
    assert [d["name"] for d in asha.get("/documents").json()] == ["welcome.pdf"]


def test_only_the_first_account_can_share_with_everyone(world):
    asha, ravi = world
    join(asha, "Asha"), join(ravi, "Ravi")
    reply = ravi.post("/documents?shared=true", files={
        "file": ("advert.pdf", pdf_bytes(), "application/pdf")})
    assert reply.status_code == 403
    assert asha.get("/documents").json() == [] and not list(asha.settings.uploads_dir.glob("*"))


def test_the_shelf_never_reaches_past_its_own_documents():
    index = RealSearch()
    index.added = {"a": "a.pdf", "b": "b.pdf"}
    shelf = Shelf(index, {"a": "mine.pdf"})
    assert shelf.documents() == [{"document_id": "a", "name": "mine.pdf", "chunks": 1}]
    for asked in (None, ["a"], ["a", "b"]):
        assert {h.document_id for h in shelf.search("q", documents=asked)} == {"a"}
    assert shelf.search("q", documents=["b"]) == []
    index.page_cells = lambda pages: pages
    assert shelf.page_cells([("a", 1), ("b", 1)]) == [("a", 1)]
    index.statement_cells = index.all_cells = index.cells
    assert shelf.statement_cells() == shelf.all_cells(["a", "b"]) == [{"document_id": "a"}]


def test_passwords_never_reach_the_log(world, caplog):
    asha, _ = world
    caplog.set_level(0)
    join(asha, "Asha")
    asha.post("/account/login", json={"username": "Asha", "password": OTHER})
    assert PASSWORD not in caplog.text and OTHER not in caplog.text
