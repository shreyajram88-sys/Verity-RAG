"""Anyone may sign up through the public link when the owner allows it, within limits."""

import time

import pytest
from fastapi.testclient import TestClient

from src.api.accounts import (MAX_FROM_ADDRESS, SIGN_UPS_A_DAY, SIGN_UPS_AN_HOUR, AccountError,
                              Accounts)
from src.api.app import create_app
from src.api.history import History
from src.api.jobs import JobStore
from src.config import Settings
from tests.test_api import PASSWORD, FakeAnswerer, ask_for, join, pdf_bytes, upload

LINK = "https://laptop.example.ts.net"


@pytest.fixture
def place(tmp_path):
    """The app with its owner logged in on the laptop, and a way to make visitors."""
    settings = Settings(_env_file=None, data_dir=tmp_path, public_url=LINK,
                        visitor_questions_per_hour=3)
    answerer = FakeAnswerer()
    app = create_app(settings, lambda: answerer, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as owner:
        join(owner, "owner")
        owner.visitor = lambda: TestClient(app, base_url=LINK, headers={"origin": LINK})
        owner.settings, owner.answerer, owner.state = settings, answerer, app.state
        yield owner


def let_in(owner, name="Ravi"):
    owner.post("/account/sign-ups", json={"open": True})
    visitor = owner.visitor()
    join(visitor, name)
    return visitor


def test_the_owner_opens_and_closes_sign_ups(place):
    details = {"username": "Ravi", "password": PASSWORD}
    visitor = place.visitor()
    assert visitor.get("/account").json()["open"] is False  # closed until the owner opens it
    assert visitor.post("/account", json=details).status_code == 403
    assert place.post("/account/sign-ups", json={"open": True}).json() == {"open": True}
    assert visitor.get("/account").json()["open"] is True
    assert visitor.post("/account", json=details).status_code == 201

    assert visitor.post("/account/sign-ups", json={"open": False}).status_code == 403
    assert place.visitor().post("/account/sign-ups", json={"open": False}).status_code == 401
    place.post("/account/sign-ups", json={"open": False})
    assert place.visitor().post("/account", json={**details, "username": "Mina"}).status_code == 403
    assert visitor.get("/chats").status_code == 200  # those already in stay in


def test_opening_sign_ups_lasts_after_a_restart(tmp_path):
    Accounts(tmp_path / "a.db").set_open(True)
    assert Accounts(tmp_path / "a.db").is_open()


def test_one_address_can_make_only_a_few_accounts(tmp_path):
    accounts = Accounts(tmp_path / "a.db")
    for n in range(SIGN_UPS_AN_HOUR):
        accounts.sign_up(f"user{n}", PASSWORD, "203.0.113.9")
    with pytest.raises(AccountError) as refused:
        accounts.sign_up("another", PASSWORD, "203.0.113.9")
    assert refused.value.status == 429
    accounts.sign_up("elsewhere", PASSWORD, "198.51.100.7")
    accounts.clock = lambda: time.time() + 3601
    accounts.sign_up("another", PASSWORD, "203.0.113.9")


def test_mistakes_do_not_use_up_sign_ups(tmp_path):
    accounts = Accounts(tmp_path / "a.db")
    accounts.sign_up("Ravi", PASSWORD, "203.0.113.9")
    for name, password in (("Ravi", PASSWORD), ("Mina", "short")) * SIGN_UPS_AN_HOUR:
        with pytest.raises(AccountError) as refused:
            accounts.sign_up(name, password, "203.0.113.9")
        assert refused.value.status == 400
    accounts.sign_up("Mina", PASSWORD, "203.0.113.9")


def test_only_so_many_accounts_are_made_in_a_day(tmp_path):
    accounts = Accounts(tmp_path / "a.db")
    for n in range(SIGN_UPS_A_DAY):
        accounts._run("INSERT INTO users (name, password, recovery, created) VALUES (?, '', '', ?)",
                      (f"user{n}", time.time()))
    with pytest.raises(AccountError) as refused:
        accounts.sign_up("another", PASSWORD, "203.0.113.9")
    assert refused.value.status == 429
    accounts.sign_up("local", PASSWORD)  # on the computer itself there is no limit


def test_one_address_trying_many_names_is_slowed_down(tmp_path):
    accounts = Accounts(tmp_path / "a.db")
    statuses = []
    for n in range(MAX_FROM_ADDRESS + 1):
        with pytest.raises(AccountError) as refused:
            accounts.log_in(f"name{n}", "a wrong guess", "203.0.113.9")
        statuses.append(refused.value.status)
    assert statuses == [400] * MAX_FROM_ADDRESS + [429]


def test_visitors_cannot_add_pdfs_but_the_owner_can(place):
    visitor = let_in(place)
    refused = upload(visitor, pdf_bytes())
    assert refused.status_code == 403 and "own computer" in refused.json()["detail"]
    assert not list(place.settings.uploads_dir.glob("*"))
    assert visitor.get("/account").json()["can_add"] is False
    assert place.get("/account").json()["can_add"] is True
    assert upload(place, pdf_bytes()).status_code == 202


def test_a_visitors_file_is_refused_before_it_is_read(place):
    visitor, read = let_in(place), []

    def pieces():
        for n in range(3):
            read.append(n)
            yield b"x" * 1000

    # A malformed body would be a 400 or 422 if anything had looked at it.
    assert visitor.post("/documents", content=pieces()).status_code == 403


def test_very_large_requests_are_refused(place):
    stranger = place.visitor()
    assert stranger.post("/account/login", content=b"x" * 100_000).status_code == 413
    unsized = stranger.post("/account/login", content=iter([b"x" * 1000]))
    assert unsized.status_code == 411


def test_a_visitor_can_ask_only_so_many_questions_an_hour(place):
    visitor = let_in(place)
    for _ in range(3):
        assert dict(ask_for(visitor, "what?"))["done"] == {}
    refused = visitor.post("/chat", json={"question": "what?"})
    assert refused.status_code == 429 and "3 questions" in refused.json()["detail"]
    other = let_in(place, "Mina")
    assert dict(ask_for(other, "what?"))["done"] == {}  # each person has their own
    for _ in range(4):
        assert dict(ask_for(place, "what?"))["done"] == {}  # the owner has no limit


def test_a_visitor_asks_one_question_at_a_time(place):
    visitor = let_in(place)
    me = place.settings.data_dir / "accounts.db"
    user = Accounts(me).named("Ravi")
    place.state.waiting[user.id] = time.monotonic()
    refused = visitor.post("/chat", json={"question": "what?"})
    assert refused.status_code == 429 and "last answer" in refused.json()["detail"]
    assert visitor.post("/account/delete", json={"password": PASSWORD}).status_code == 409
    place.state.waiting[user.id] = time.monotonic() - 1000  # one that never finished
    assert dict(ask_for(visitor, "what?"))["done"] == {}
    assert user.id not in place.state.waiting


def test_deleting_an_account_removes_its_chats_and_pdfs(place):
    visitor = let_in(place)
    user = Accounts(place.settings.data_dir / "accounts.db").named("Ravi")
    ask_for(visitor, "what?")
    # A PDF only this person has, as from before the link was public, and one also shared.
    store = JobStore(place.settings.data_dir / "jobs.db")
    from src.api.library import EVERYONE, Library
    library = Library(place.settings.data_dir / "accounts.db")
    place.settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    for name in ("mine", "both"):
        path = place.settings.uploads_dir / f"{name}.pdf"
        path.write_bytes(pdf_bytes())
        store.create(name, f"{name}.pdf", path, status="ready")
        library.add(user.id, name, f"{name}.pdf")
    library.add(EVERYONE, "both", "both.pdf")

    wrong = visitor.post("/account/delete", json={"password": "a wrong guess"})
    assert wrong.status_code == 400 and visitor.get("/chats").status_code == 200
    assert visitor.post("/account/delete", json={"password": PASSWORD}).status_code == 204
    assert visitor.get("/chats").status_code == 401
    assert visitor.post("/account/login", json={"username": "Ravi", "password": PASSWORD}).status_code == 400
    assert History(place.settings.data_dir / "history.db").of(user.id).chats() == []
    assert [p.name for p in place.settings.uploads_dir.glob("*")] == ["both.pdf"]
    assert store.get("mine") is None and library.owners("both") == [EVERYONE]
    join(visitor, "Ravi")  # the name is free again, and starts with nothing
    assert visitor.get("/chats").json() == []


def test_the_owners_account_cannot_be_deleted(place):
    """The next account would become the owner."""
    let_in(place)
    refused = place.post("/account/delete", json={"password": PASSWORD})
    assert refused.status_code == 403 and place.get("/chats").status_code == 200


def test_visitors_are_not_told_where_files_are_kept(place):
    visitor = let_in(place)
    assert str(place.settings.data_dir) not in visitor.get("/health").text
    assert place.get("/health").json()["storage"] == str(place.settings.data_dir)


def test_the_privacy_note_can_be_read_without_an_account(place):
    page = place.visitor().get("/static/privacy.html")
    assert page.status_code == 200 and "owner" in page.text and "delete" in page.text.lower()


def test_the_owner_can_let_another_account_add_pdfs(place):
    friend, stranger = let_in(place, "friend"), let_in(place, "stranger")
    accounts = Accounts(place.settings.data_dir / "accounts.db")
    accounts.let_add(accounts.named("friend"), True)
    assert friend.get("/account").json()["can_add"] is True
    assert friend.get("/account").json()["owner"] is False
    assert upload(friend, pdf_bytes()).status_code == 202
    assert len(friend.get("/documents").json()) == len(stranger.get("/documents").json()) + 1
    assert stranger.get("/account").json()["can_add"] is False
    assert upload(stranger, pdf_bytes()).status_code == 403
    accounts.let_add(accounts.named("friend"), False)
    assert upload(friend, pdf_bytes()).status_code == 403
