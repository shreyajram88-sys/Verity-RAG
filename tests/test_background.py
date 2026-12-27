"""Verity without a window: it comes back by itself, and one command ends it."""

import os
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from scripts import autostart, background, start
from src.config import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, api_port=1, _env_file=None)


class Runs:
    """Each run of Verity lasts the next number of seconds; after the last one the test ends."""

    def __init__(self, monkeypatch, lasting):
        self.now, self.lasting, self.waits, self.count = 0.0, list(lasting), [], 0
        monkeypatch.setattr(background, "already_running", lambda url: False)
        monkeypatch.setattr(background, "run_once", self.run)
        monkeypatch.setattr(background.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(background.time, "sleep", self.sleep)

    def run(self, settings):
        if not self.lasting:
            raise KeyboardInterrupt
        self.count += 1
        self.now += self.lasting.pop(0)

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


def test_it_starts_again_when_it_stops(settings, monkeypatch):
    runs = Runs(monkeypatch, [3600, 3600])
    with pytest.raises(KeyboardInterrupt):
        background.keep_running(settings)
    assert runs.count == 2 and runs.waits == [5, 5]


def test_it_waits_longer_each_time_it_cannot_stay_up(settings, monkeypatch):
    runs = Runs(monkeypatch, [1] * 8 + [3600])
    with pytest.raises(KeyboardInterrupt):
        background.keep_running(settings)
    assert runs.waits == [5, 10, 20, 40, 80, 160, 300, 300, 5]


def test_it_leaves_a_verity_someone_else_started_alone(settings, monkeypatch):
    runs = Runs(monkeypatch, [])
    answers = iter([True, True, False])
    monkeypatch.setattr(background, "already_running", lambda url: next(answers))
    with pytest.raises(KeyboardInterrupt):
        background.keep_running(settings)
    assert runs.count == 0 and runs.waits == [15, 15]


def test_what_verity_said_before_it_stopped_is_kept(settings, monkeypatch):
    monkeypatch.setattr(background, "_COMMAND", ["-c", "import sys; print('first ₹'); sys.exit(3)"])
    assert background.run_once(settings) == 3
    monkeypatch.setattr(background, "_COMMAND", ["-c", "print('second')"])
    assert background.run_once(settings) == 0
    logs = settings.data_dir / "logs"
    assert "second" in (logs / "start.log").read_text("utf-8")
    assert "first ₹" in (logs / "start.previous.log").read_text("utf-8")


def test_only_one_keeps_verity_running(settings):
    assert background.running(settings) is None
    background.claim(settings)
    assert background.running(settings).pid == os.getpid()


def test_a_number_windows_gave_to_another_program_is_not_verity(settings):
    (settings.data_dir / "background.json").write_text(f'{{"pid": {os.getpid()}, "created": 1.0}}')
    assert background.running(settings) is None
    assert background.stop(settings) is False  # and it is certainly not ended


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_stopping_ends_verity_but_not_ollama(settings, tmp_path):
    ollama = tmp_path / "ollama.exe"
    ollama.write_bytes((Path(os.environ["SystemRoot"]) / "System32/PING.EXE").read_bytes())
    script = (
        "import subprocess, sys\n"
        "from scripts import background\n"
        "from src.config import Settings\n"
        f"s = Settings(data_dir={str(tmp_path)!r}, api_port=1, _env_file=None)\n"
        "background.claim(s)\n"
        f"subprocess.Popen([{str(ollama)!r}, '-n', '60', '127.0.0.1'], stdout=subprocess.DEVNULL)\n"
        "background._COMMAND = ['-c', 'import time; time.sleep(60)']\n"
        "background.run_once(s)\n")
    keeper = subprocess.Popen([sys.executable, "-c", script], cwd=background.PROJECT_ROOT)
    other = None
    try:
        end = time.time() + 20
        family = []
        while time.time() < end and len({p.name() for p in family} | {""}) < 3:
            time.sleep(0.3)
            found = background.running(settings)
            family = found.children(recursive=True) if found else []
        other = next(p for p in family if p.name() == "ollama.exe")
        python = [p for p in family if p.name().startswith("python")]
        assert python and background.stop(settings)
        psutil.wait_procs(python, timeout=5)
        assert not any(p.is_running() for p in python) and other.is_running()
        assert background.running(settings) is None and not background.stop(settings)
    finally:
        keeper.kill()
        if other:
            other.kill()


def test_a_start_without_a_window_never_waits_for_a_key(monkeypatch):
    monkeypatch.setattr(start, "already_running", lambda url: False)
    monkeypatch.setattr(start, "problem", lambda settings: "Ollama is not running.")
    monkeypatch.setattr(start.time, "sleep", lambda seconds: None)
    monkeypatch.setattr("builtins.input", lambda text="": pytest.fail("nobody can press a key"))
    assert start.main(["--hidden"]) == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_windows_starts_it_hidden_and_the_start_menu_can_stop_it(tmp_path):
    startup, menu = tmp_path / "startup", tmp_path / "menu"
    startup.mkdir(), menu.mkdir()
    (menu / "Verity RAG.lnk").write_text("the installed app")
    autostart.turn_on(startup, menu)
    text = {p.name: p.read_bytes().decode("utf-16-le", "ignore")
            + p.read_bytes()[1:].decode("utf-16-le", "ignore")
            for folder in (startup, menu) for p in folder.iterdir()}
    assert set(text) == {"Verity RAG.lnk", "Start Verity RAG.lnk", "Stop Verity RAG.lnk"}
    assert "-m scripts.background open" in text["Start Verity RAG.lnk"]
    assert "-m scripts.background stop" in text["Stop Verity RAG.lnk"]
    assert "pythonw.exe" in (startup / "Verity RAG.lnk").read_bytes().decode("latin-1")
    assert autostart.turn_off(startup, menu)
    assert [p.name for p in menu.iterdir()] == ["Verity RAG.lnk"] and not list(startup.iterdir())


def test_start_in_the_menu_opens_the_page_whether_or_not_verity_runs(settings, monkeypatch):
    did = []
    monkeypatch.setattr(background, "get_settings", lambda: settings)
    monkeypatch.setattr(background, "_open_when_ready", lambda url: did.append("page"))
    monkeypatch.setattr(background, "keep_running",
                        lambda settings: (time.sleep(0.2), did.append("keep")))
    assert background.main(["open"]) == 0 and sorted(did) == ["keep", "page"]
    did.clear()  # this process is now the one that keeps it running
    assert background.main(["open"]) == 0 and did == ["page"]
    did.clear()
    assert background.main([]) == 0 and did == []
