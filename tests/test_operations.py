"""Logs, ten users at once, and backup and restore. No models are needed."""

import json
import logging
import os
import socket
import sqlite3
import sys
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from scripts import allow_adding, autostart, backup, start
from src.agent.answer import Answer
from src.agent.verify import Evidence, Sentence
from src.api.__main__ import missing_models, stay_offline
from src.api.accounts import Accounts
from src.api.app import create_app
from src.api.jobs import JobStore
from src.api.logs import setup_logs
from src.api.timing import collect, stage
from src.config import Settings
from tests.test_api import PASSWORD, FakeAnswerer, events, join, pdf_bytes
from tests.test_e2e import free_port


class Echo(FakeAnswerer):
    """Answers with the question itself, slowly enough for requests to overlap."""

    def answer(self, question, documents=None):
        with stage("model"):
            time.sleep(0.03)
        if "crash" in question:
            raise RuntimeError("secret detail")
        source = Evidence("E1", 1, None, "text")
        return Answer(question, [Sentence(f"You asked {question} [E1].", ("E1",))], [source], False)


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path / "data")


@pytest.fixture
def logs(settings):
    path = setup_logs(settings, "verity")
    yield lambda: [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    for handler in list(logging.getLogger().handlers):
        if getattr(handler, "baseFilename", "") == str(path):
            logging.getLogger().removeHandler(handler)
            handler.close()


@pytest.fixture
def client(settings, logs):
    app = create_app(settings, Echo, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as built:
        join(built)
        yield built


# ---- logs ----

def test_every_request_is_logged_with_the_id_the_browser_receives(client, logs):
    response = client.get("/documents")
    request_id = response.headers["x-request-id"]
    [entry] = [e for e in logs() if e.get("request_id") == request_id]
    assert (entry["event"], entry["method"], entry["path"], entry["status"]) == (
        "request", "GET", "/documents", 200)
    assert entry["ms"] >= 0 and entry["time"]


def test_an_answer_is_logged_with_its_step_timings_but_not_its_words(client, logs):
    response = client.post("/chat", json={"question": "my private salary question"})
    [entry] = [e for e in logs() if e["event"] == "answer"]
    assert entry["request_id"] == response.headers["x-request-id"]
    assert entry["outcome"] == "answered" and entry["steps_ms"]["model"] >= 25
    assert entry["ms"] >= entry["steps_ms"]["model"] and "waited_ms" in entry
    assert "salary" not in json.dumps(logs())


def test_a_failure_gives_the_user_a_reference_and_the_log_the_detail(client, logs):
    response = client.post("/chat", json={"question": "crash please"})
    message = events(response)[0][1]["message"]
    reference = response.headers["x-request-id"]
    assert reference in message and "secret detail" not in message
    failure = next(e for e in logs() if e.get("error"))
    assert failure["request_id"] == reference and "secret detail" in failure["error"]


def test_logs_do_not_grow_without_limit(settings):
    from logging.handlers import RotatingFileHandler

    path = setup_logs(settings, "limits")
    [handler] = [h for h in logging.getLogger().handlers
                 if isinstance(h, RotatingFileHandler) and h.baseFilename == str(path)]
    assert 0 < handler.maxBytes <= 10_000_000 and 0 < handler.backupCount <= 10
    logging.getLogger().removeHandler(handler)
    handler.close()


def test_steps_are_timed_only_while_being_collected():
    with stage("ignored"):
        pass
    with collect() as steps:
        with stage("search"):
            time.sleep(0.01)
        with stage("search"):
            time.sleep(0.01)
    assert list(steps) == ["search"] and steps["search"] >= 18


# ---- ten users at once ----

def test_ten_users_at_once_each_get_their_own_answer(settings):
    app = create_app(settings, Echo, start_worker=False)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    gate = threading.Barrier(10)

    def user(number):
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30) as api:
            join(api, f"user{number}")
            chat, replies = None, []
            for turn in range(3):
                gate.wait(20)
                question = f"user {number} turn {turn}"
                reply = dict(events(api.post("/chat", json={"question": question, "chat_id": chat})))
                chat = reply["saved"]["chat_id"]
                replies.append(question in reply["sentence"]["text"])
            saved = [e["question"] for e in api.get(f"/chats/{chat}").json()["entries"]]
            alone = len(api.get("/chats").json()) == 1  # nobody else's chats are listed
            return alone and all(replies) and saved == [f"user {number} turn {t}" for t in range(3)]

    try:
        with ThreadPoolExecutor(10) as pool:
            assert all(pool.map(user, range(10)))
    finally:
        server.should_exit = True
        thread.join(10)


# ---- backup and restore ----

@pytest.fixture
def filled(settings, tmp_path):
    """A data folder with one uploaded PDF, one kept in the project folder, and a chat."""
    outside = tmp_path / "samples" / "sample.pdf"
    outside.parent.mkdir()
    outside.write_bytes(pdf_bytes(text="sample"))
    app = create_app(settings, Echo, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as api:
        join(api)
        api.post("/documents", files={"file": ("up.pdf", pdf_bytes(), "application/pdf")})
        api.post("/chat", json={"question": "remember me"})
    JobStore(settings.data_dir / "jobs.db").create("abc", "sample.pdf", outside, status="ready")
    (settings.qdrant_path).mkdir()
    (settings.qdrant_path / "meta.json").write_text("{}")
    (settings.data_dir / "logs").mkdir(exist_ok=True)
    (settings.data_dir / "logs" / "verity.jsonl").write_text("not needed")
    return settings


def test_a_backup_restores_everything_on_another_computer(filled, tmp_path):
    archive = backup.save(filled, tmp_path / "backups")
    (tmp_path / "samples" / "sample.pdf").unlink()  # the other computer has no project samples

    moved = Settings(_env_file=None, data_dir=tmp_path / "elsewhere")
    assert backup.restore(moved, archive) is None  # nothing was there to set aside
    with sqlite3.connect(moved.data_dir / "history.db") as db:
        assert db.execute("SELECT question FROM history").fetchall() == [("remember me",)]
    db.close()
    assert Accounts(moved.data_dir / "accounts.db").log_in("tester", PASSWORD)
    for job in JobStore(moved.data_dir / "jobs.db").all():
        assert str(moved.data_dir) in job.path and open(job.path, "rb").read(5) == b"%PDF-"
    assert (moved.qdrant_path / "meta.json").is_file()
    assert not (moved.data_dir / "logs").exists()


def test_restoring_sets_the_current_data_aside_instead_of_deleting_it(filled, tmp_path):
    archive = backup.save(filled, tmp_path / "backups")
    (filled.data_dir / "history.db").write_bytes(b"newer data")
    aside = backup.restore(filled, archive)
    assert (aside / "history.db").read_bytes() == b"newer data"
    with sqlite3.connect(filled.data_dir / "history.db") as db:
        assert db.execute("SELECT COUNT(*) FROM history").fetchone() == (1,)
    db.close()


@pytest.mark.parametrize("damage", ["changed", "missing", "escape", "not a zip"])
def test_a_damaged_or_hostile_backup_changes_nothing(filled, tmp_path, damage):
    good = backup.save(filled, tmp_path / "backups")
    bad = tmp_path / "bad.zip"
    if damage == "not a zip":
        bad.write_bytes(b"hello")
    else:
        with zipfile.ZipFile(good) as source, zipfile.ZipFile(bad, "w") as out:
            for name in source.namelist():
                content = source.read(name)
                if name == "history.db" and damage == "missing":
                    continue
                if name == "history.db" and damage == "changed":
                    content += b"x"
                out.writestr(name, content)
            if damage == "escape":
                out.writestr("../evil.txt", "x")
    before = (filled.data_dir / "history.db").read_bytes()
    with pytest.raises(backup.BackupError):
        backup.restore(filled, bad)
    assert (filled.data_dir / "history.db").read_bytes() == before
    assert not (tmp_path / "evil.txt").exists()


def test_backup_waits_until_the_app_is_closed(filled, tmp_path):
    from qdrant_client import QdrantClient

    (filled.qdrant_path / "meta.json").unlink()
    client = QdrantClient(path=str(filled.qdrant_path))  # as the running app holds it
    try:
        with pytest.raises(backup.BackupError, match="Close the app"):
            backup.save(filled, tmp_path / "backups")
    finally:
        client.close()


# ---- starting ----

@pytest.fixture
def ollama(monkeypatch):
    """Stands in for Ollama: its installed models, or None when it is not running."""
    if sys.modules.get("torch", True) is None:  # blocked by Windows, as an earlier test found
        monkeypatch.delitem(sys.modules, "torch")
    state = {"models": ["qwen3.5:4b"]}
    monkeypatch.setattr(start, "installed_models", lambda settings: state["models"])
    monkeypatch.setattr(start, "start_ollama", lambda settings: None)
    return state


def test_start_finds_nothing_wrong_when_all_is_ready(ollama):
    assert start.problem(Settings(_env_file=None, api_port=free_port())) is None


def test_start_explains_what_to_fix(ollama, monkeypatch):
    settings = Settings(_env_file=None, api_port=free_port())
    ollama["models"] = ["other:1b"]
    assert "ollama pull qwen3.5:4b" in start.problem(settings)
    ollama["models"] = None
    assert "Ollama is not running" in start.problem(settings)
    monkeypatch.setattr(start, "_PACKAGES", ("not_a_real_package",))
    assert "requirements.lock.txt" in start.problem(settings)


def test_start_notices_a_busy_port(ollama):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        assert f"port {port}" in start.problem(Settings(_env_file=None, api_port=port))


def test_hugging_face_is_not_contacted_once_the_models_are_here(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    assert not stay_offline(settings) and "HF_HUB_OFFLINE" not in os.environ
    for folder in [*(tmp_path / "hub" / f"models--{n.replace('/', '--')}"
                     for n in missing_models(settings)[:-1]),
                   settings.data_dir / "models" / "models--Qdrant--bm25"]:
        (folder / "snapshots" / "abc").mkdir(parents=True)
        (folder / "snapshots" / "abc" / "config.json").write_text("{}")
    assert stay_offline(settings) and os.environ["HF_HUB_OFFLINE"] == "1"
    monkeypatch.delenv("HF_HUB_OFFLINE")


@pytest.fixture
def started(monkeypatch):
    """Records what starting would do, without doing it."""
    done = []
    monkeypatch.setattr(start, "serve", lambda: done.append("serve"))
    monkeypatch.setattr(start, "missing_models", lambda settings: [])
    monkeypatch.setattr(start, "use_graphics_card", lambda settings: True)
    monkeypatch.setattr(start, "already_running", lambda url: False)
    monkeypatch.setattr(start.webbrowser, "open", lambda url: done.append("browser"))
    monkeypatch.setattr(start, "_open_when_ready", lambda url: done.append("browser"))
    monkeypatch.setattr(start.time, "sleep", lambda seconds: done.append("wait"))
    return done


def test_starting_at_login_does_not_open_the_browser(started, monkeypatch):
    monkeypatch.setattr(start, "problem", lambda settings: None)
    assert start.main(["--at-login"]) == 0 and started == ["serve"]


def test_starting_at_login_waits_for_windows_to_be_ready(started, monkeypatch):
    answers = iter(["Ollama is not running.", "Ollama is not running.", None])
    monkeypatch.setattr(start, "problem", lambda settings: next(answers))
    assert start.main(["--at-login"]) == 0 and started == ["wait", "wait", "serve"]


def test_starting_at_login_gives_up_and_leaves_the_reason_on_screen(started, monkeypatch, capsys):
    monkeypatch.setattr(start, "problem", lambda settings: "Ollama is not running.")
    monkeypatch.setattr("builtins.input", lambda text="": started.append("read") or "")
    assert start.main(["--at-login"]) == 1
    assert "serve" not in started and started[-1] == "read"
    assert "Ollama is not running." in capsys.readouterr().out


def test_starting_by_hand_still_opens_the_browser_and_stops_at_once(started, monkeypatch):
    monkeypatch.setattr(start, "problem", lambda settings: None)
    assert start.main([]) == 0 and sorted(started) == ["browser", "serve"]
    started.clear()
    monkeypatch.setattr(start, "problem", lambda settings: "Ollama is not running.")
    assert start.main([]) == 1 and started == []


def test_starting_at_login_does_nothing_when_verity_is_already_running(started, monkeypatch):
    monkeypatch.setattr(start, "already_running", lambda url: True)
    assert start.main(["--at-login"]) == 0 and started == []


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_starting_with_windows_can_be_turned_on_and_off(tmp_path):
    folder = tmp_path / "it's a folder"
    folder.mkdir()
    (folder / "Other app.lnk").write_text("someone else's")
    menu = tmp_path / "menu"
    menu.mkdir()
    made = autostart.turn_on(folder, menu)
    assert made.name == "Verity RAG.lnk" and made.stat().st_size > 0
    content = made.read_bytes()
    assert "-m scripts.background".encode("utf-16-le") in content
    assert autostart.turn_on(folder, menu) == made  # a second time changes nothing
    assert autostart.turn_off(folder, menu) and not autostart.turn_off(folder, menu)
    assert [p.name for p in folder.iterdir()] == ["Other app.lnk"]


class FakeOllama:
    """The Ollama program: `memory` is what it reports using of the graphics card, start by start."""

    def __init__(self, monkeypatch, memory: list[int | None], ours: bool = True):
        self.memory, self.events = memory, []
        monkeypatch.setattr(start.shutil, "which", lambda name: name)
        monkeypatch.setattr(start, "_ollama", self if ours else None)
        monkeypatch.setattr(start, "graphics_memory", lambda settings: self.memory[0])
        monkeypatch.setattr(start, "unload_model", lambda settings: self.events.append("unload"))
        monkeypatch.setattr(start, "installed_models", lambda settings: None)
        monkeypatch.setattr(start, "start_ollama", self.start)
        monkeypatch.setattr(start.time, "sleep", lambda seconds: self.events.append(seconds))

    def start(self, settings, wait=30):
        self.events.append("start")
        self.memory.pop(0)
        return ["qwen3.5:4b"]

    def poll(self):
        return None

    def terminate(self):
        self.events.append("stop")

    def wait(self, timeout=None):
        return 0


def test_ollama_is_left_alone_when_it_uses_the_graphics_card(monkeypatch):
    ollama = FakeOllama(monkeypatch, [3_000_000_000])
    assert start.use_graphics_card(Settings(_env_file=None)) and ollama.events == []


def test_ollama_started_during_its_own_update_is_restarted_until_it_finds_the_card(monkeypatch):
    ollama = FakeOllama(monkeypatch, [0, 0, 3_000_000_000])
    assert start.use_graphics_card(Settings(_env_file=None))
    assert [e for e in ollama.events if isinstance(e, str)] == ["unload", "stop", "start"] * 2
    assert any(e == 60 for e in ollama.events)  # the update needs time to finish


def test_an_ollama_that_verity_did_not_start_is_never_stopped(monkeypatch, capsys):
    ollama = FakeOllama(monkeypatch, [0], ours=False)
    assert not start.use_graphics_card(Settings(_env_file=None))
    assert ollama.events == [] and "slow" in capsys.readouterr().out


def test_a_computer_without_a_graphics_card_is_not_checked(monkeypatch):
    ollama = FakeOllama(monkeypatch, [0])
    monkeypatch.setattr(start.shutil, "which", lambda name: None)
    assert not start.use_graphics_card(Settings(_env_file=None)) and ollama.events == []


def test_ollama_is_not_restarted_for_ever(monkeypatch):
    ollama = FakeOllama(monkeypatch, [0] * 50)
    assert not start.use_graphics_card(Settings(_env_file=None))
    assert ollama.events.count("stop") <= 6


def test_an_account_is_allowed_to_add_pdfs_from_this_computer(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(allow_adding, "get_settings", lambda: Settings(_env_file=None, data_dir=tmp_path))
    accounts = Accounts(tmp_path / "accounts.db")
    accounts.sign_up("Asha", PASSWORD)
    second, _ = accounts.sign_up("Mina", PASSWORD)
    assert allow_adding.main(["mina"]) == 0 and accounts.can_add(second)
    assert allow_adding.main(["mina"]) == 0  # a second time changes nothing
    assert allow_adding.main(["mina", "off"]) == 0 and not accounts.can_add(second)
    assert allow_adding.main(["nobody"]) == 1 and allow_adding.main([]) == 2
    assert "no longer" in capsys.readouterr().out
