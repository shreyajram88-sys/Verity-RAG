"""The page opens while the search model is still loading, which can take minutes after a login."""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from src.api import app as api
from src.config import Settings
from tests.test_api import FakeAnswerer, events, join


@pytest.fixture
def slow(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "_QUICK_START", 0.05)
    monkeypatch.setattr(api, "_STILL_STARTING", 0.05)
    loaded = threading.Event()

    def load():
        assert loaded.wait(20)
        return FakeAnswerer()

    app = api.create_app(Settings(_env_file=None, data_dir=tmp_path), load, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        join(client)
        client.loaded = loaded
        yield client
        loaded.set()


def health_when(client, ready):
    end = time.time() + 5
    while (found := client.get("/health").json())["ready"] is not ready and time.time() < end:
        time.sleep(0.02)
    return found


def test_the_page_and_chats_open_before_the_model_is_loaded(slow, monkeypatch):
    monkeypatch.setattr(api, "_device", lambda: pytest.fail("this would wait for the loading"))
    assert slow.get("/").status_code == 200
    assert slow.get("/documents").json() == [] and slow.get("/chats").json() == []
    assert slow.get("/health").json()["ready"] is False
    monkeypatch.setattr(api, "_device", lambda: "CPU")
    slow.loaded.set()
    assert health_when(slow, True)["device"] == "CPU"


def test_a_question_asked_early_is_answered_when_the_model_is_loaded(slow, monkeypatch):
    monkeypatch.setattr(api, "CHAT_TIMEOUT", 0.3)  # loading must not use up the time to answer
    threading.Timer(0.8, slow.loaded.set).start()
    found = events(slow.post("/chat", json={"question": "What is one?"}))
    names = [name for name, _ in found]
    assert names[0] == "starting" and "sentence" in names and names[-1] == "done"


def test_a_quick_start_says_nothing_about_starting(tmp_path):
    app = api.create_app(Settings(_env_file=None, data_dir=tmp_path), FakeAnswerer, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        join(client)
        assert client.get("/health").json()["ready"] is True
        assert "starting" not in dict(events(client.post("/chat", json={"question": "One?"})))


def test_verity_stops_when_it_cannot_load_so_that_it_is_started_again(tmp_path, monkeypatch):
    stopped = threading.Event()
    monkeypatch.setattr(api, "_give_up", stopped.set)

    def broken():
        raise RuntimeError("the index is damaged")

    app = api.create_app(Settings(_env_file=None, data_dir=tmp_path), broken, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert stopped.wait(5) and client.get("/health").json()["ready"] is False
