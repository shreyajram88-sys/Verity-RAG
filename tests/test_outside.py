"""Reaching Verity from other devices through a secure link (PUBLIC_URL)."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.api.accounts import MAX_FAILURES, AccountError, Accounts
from src.api.app import create_app
from src.config import Settings
from tests.test_api import PASSWORD, FakeAnswerer, ask_for, events, join, pdf_bytes, upload

LINK = "https://laptop.example.ts.net"


@pytest.fixture
def places(tmp_path):
    """The same app opened on the laptop and through the link."""
    app = create_app(Settings(_env_file=None, data_dir=tmp_path, public_url=LINK), FakeAnswerer,
                     start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as here:
        yield here, TestClient(app, base_url=LINK, headers={"origin": LINK})


@pytest.mark.parametrize("url", ["http://laptop.example.ts.net", "https://", "laptop.example.ts.net",
                                 "https://a.example/path", "https://user@a.example"])
def test_only_a_plain_secure_link_is_accepted(url):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, public_url=url)
    assert Settings(_env_file=None, public_url=LINK + "/").public_url == LINK


def test_without_a_link_the_app_stays_on_this_computer(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path), FakeAnswerer, start_worker=False)
    with TestClient(app, base_url=LINK) as outside:
        assert outside.get("/").status_code == 400


def test_only_the_configured_link_is_let_in(places):
    here, outside = places
    assert outside.get("/").status_code == 200
    assert outside.get("/", headers={"host": "evil.example"}).status_code == 400
    assert outside.post("/account/login", json={"username": "a", "password": "b"},
                        headers={"origin": "https://evil.example"}).status_code == 403


def test_the_first_account_can_only_be_made_on_the_computer(places):
    here, outside = places
    details = {"username": "stranger", "password": PASSWORD}
    refused = outside.post("/account", json=details)
    assert refused.status_code == 403 and "on the computer" in refused.json()["detail"]
    # A tunnel that rewrites the address is recognised by the headers it adds.
    assert here.post("/account", json=details,
                     headers={"x-forwarded-for": "203.0.113.9"}).status_code == 403
    join(here, "owner")


def test_new_people_need_the_invite_link(places):
    here, outside = places
    join(here, "owner")
    link = here.get("/account").json()["invite"]
    address, code = link.split("/#invite=")
    assert address == LINK and len(code) >= 12

    details = {"username": "Ravi", "password": PASSWORD}
    for attempt in (details, {**details, "invite": "wrong"}):
        refused = outside.post("/account", json=attempt)
        assert refused.status_code == 403 and "invite link" in refused.json()["detail"]
    made = outside.post("/account", json={**details, "invite": code})
    assert made.status_code == 201 and "secure" in made.headers["set-cookie"].lower()
    assert outside.get("/account").json()["invite"] is None  # only the owner hands them out
    assert outside.post("/account/invite").status_code == 403
    assert upload(outside, pdf_bytes()).status_code == 403  # only the owner adds PDFs
    assert dict(ask_for(outside, "what?"))["done"] == {}


def test_a_new_invite_link_ends_the_old_one(places):
    here, outside = places
    join(here, "owner")
    old = here.get("/account").json()["invite"]
    new = here.post("/account/invite").json()["invite"]
    assert new != old and here.get("/account").json()["invite"] == new
    details = {"username": "Ravi", "password": PASSWORD}
    assert outside.post("/account", json={**details, "invite": old[-12:]}).status_code == 403
    assert outside.post("/account", json={**details, "invite": new.split("=")[1]}).is_success


def test_strangers_learn_nothing_about_the_computer(places):
    here, outside = places
    assert outside.get("/health").json().keys() == {"status"}
    for path in ("/docs", "/openapi.json", "/documents", "/chats"):
        assert outside.get(path).status_code == 401


def test_a_shared_link_has_a_preview_picture(places):
    here, outside = places
    page = outside.get("/").text
    assert f'<meta property="og:image" content="{LINK}/icon-512.png">' in page
    assert f'<meta property="og:url" content="{LINK}/">' in page


def test_a_stranger_guessing_does_not_lock_the_owner_out(tmp_path):
    accounts = Accounts(tmp_path / "accounts.db")
    accounts.sign_up("owner", PASSWORD)
    for _ in range(MAX_FAILURES + 1):
        with pytest.raises(AccountError):
            accounts.log_in("owner", "a wrong guess", "203.0.113.9")
    assert accounts.log_in("owner", PASSWORD, "198.51.100.7").name == "owner"
    answers = []
    for n in range(100):  # guesses spread over many addresses are slowed too
        with pytest.raises(AccountError) as refused:
            accounts.log_in("owner", "a wrong guess", f"203.0.113.{n}")
        answers.append(refused.value.status)
    assert answers.count(400) <= 50 and answers[-1] == 429
