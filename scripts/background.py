"""Keep Verity running without a window, and start it again if it stops.

    .\\.venv\\Scripts\\pythonw.exe -m scripts.background         keep it running
    .\\.venv\\Scripts\\pythonw.exe -m scripts.background open    the same, and open the page
    .\\.venv\\Scripts\\python.exe -m scripts.background stop     stop it

scripts.autostart makes Windows do the first at login, and puts the other two in the Start menu.
What Verity prints goes to logs\\start.log in the data folder.
"""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

from scripts.start import _open_when_ready, already_running
from src.config import PROJECT_ROOT, Settings, get_settings

_COMMAND = ["-m", "scripts.start", "--hidden"]
_FIRST_WAIT, _LONGEST_WAIT = 5, 300  # seconds before starting again
_STAYED_UP = 600  # after this many seconds the next stop is a new problem, not the same one


def _note(settings: Settings) -> Path:
    return settings.data_dir / "background.json"


def claim(settings: Settings) -> None:
    """Write down which process keeps Verity running, so that it can be found and stopped."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    me = psutil.Process()
    _note(settings).write_text(json.dumps({"pid": me.pid, "created": me.create_time()}), "utf-8")


def running(settings: Settings) -> psutil.Process | None:
    try:
        note = json.loads(_note(settings).read_text("utf-8"))
        process = psutil.Process(note["pid"])
        # Windows gives the number of an ended process to a new one, so the time must match too.
        return process if process.create_time() == note["created"] else None
    except (OSError, ValueError, KeyError, psutil.Error):
        return None


def run_once(settings: Settings) -> int:
    """Run Verity until it stops."""
    logs = settings.data_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / "start.log"
    try:
        if log.exists():
            log.replace(logs / "start.previous.log")  # why it stopped is at the end of it
    except OSError:
        pass  # someone is reading it
    python = Path(sys.executable).with_name("python.exe" if os.name == "nt" else "python")
    with log.open("w", encoding="utf-8") as output:
        return subprocess.run(
            [str(python), *_COMMAND], cwd=PROJECT_ROOT, stdin=subprocess.DEVNULL, stdout=output,
            stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}).returncode


def keep_running(settings: Settings) -> None:
    url = f"http://127.0.0.1:{settings.api_port}"
    wait = _FIRST_WAIT
    while True:
        if already_running(url):  # started by hand in a window
            time.sleep(15)
            continue
        began = time.monotonic()
        run_once(settings)
        if time.monotonic() - began >= _STAYED_UP:
            wait = _FIRST_WAIT
        time.sleep(wait)
        wait = min(wait * 2, _LONGEST_WAIT)


def stop(settings: Settings) -> bool:
    """End Verity and what keeps it running. Ollama is left alone: other programs may use it."""
    keeper = running(settings)
    if keeper is None:
        return False
    family = [keeper, *(p for p in keeper.children(recursive=True)
                        if p.name().lower().startswith("python"))]
    for process in family:  # the keeper first, or it would start Verity again
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(family, timeout=10)
    _note(settings).unlink(missing_ok=True)
    return True


def _say(text: str) -> None:
    if sys.stdout is not None:
        print(text)
    elif os.name == "nt":  # from the Start menu there is no window to print in
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, "Verity RAG", 0x40)


def main(arguments: list[str]) -> int:
    settings = get_settings()
    url = f"http://127.0.0.1:{settings.api_port}"
    if arguments == ["stop"]:
        if stop(settings):
            _say("Verity is stopped, and so is the public link. "
                 "To start it again, open Start Verity RAG from the Start menu.")
        elif already_running(url):
            _say("Verity is running in a window. Close that window to stop it.")
        else:
            _say("Verity is not running.")
        return 0
    if arguments not in ([], ["open"]):
        print("Use:  python -m scripts.background   (add open or stop)")
        return 1
    if running(settings):
        if arguments:
            _open_when_ready(url)
        return 0
    claim(settings)
    if arguments:
        threading.Thread(target=_open_when_ready, args=(url,), daemon=True).start()
    keep_running(settings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
