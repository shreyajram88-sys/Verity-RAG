"""Start Verity by itself when you log in to Windows, or stop doing so.

    .\\.venv\\Scripts\\python.exe -m scripts.autostart on
    .\\.venv\\Scripts\\python.exe -m scripts.autostart off

It adds one shortcut to your Startup folder, which runs Verity without a window (see
scripts.background), and two to your Start menu: Start Verity RAG and Stop Verity RAG.
"""

import os
import subprocess
import sys
from pathlib import Path

from src.config import PROJECT_ROOT

MENU = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"
STARTUP = MENU / "Startup"
_NAME = "Verity RAG.lnk"
# The app installed from the browser is also "Verity RAG" in the Start menu, so not that name.
_IN_MENU = {"Start Verity RAG.lnk": "open", "Stop Verity RAG.lnk": "stop"}
_MAKE = """
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:VERITY_LINK)
$link.TargetPath = $env:VERITY_PYTHON
$link.Arguments = $env:VERITY_ARGUMENTS
$link.WorkingDirectory = $env:VERITY_FOLDER
$link.Description = $env:VERITY_ABOUT
$link.Save()
"""


def _shortcut(link: Path, word: str, about: str) -> None:
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", _MAKE], check=True,
        env={**os.environ, "VERITY_LINK": str(link), "VERITY_FOLDER": str(PROJECT_ROOT),
             "VERITY_PYTHON": str(PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"),
             "VERITY_ARGUMENTS": f"-m scripts.background {word}".strip(), "VERITY_ABOUT": about})


def turn_on(folder: Path = STARTUP, menu: Path = MENU) -> Path:
    link = folder / _NAME
    link.unlink(missing_ok=True)  # an older one also asked for a minimised window
    _shortcut(link, "", "Starts Verity RAG when you log in")
    for name, word in _IN_MENU.items():
        _shortcut(menu / name, word, f"{word.capitalize()} Verity RAG")
    return link


def turn_off(folder: Path = STARTUP, menu: Path = MENU) -> bool:
    link = folder / _NAME
    found = link.exists()
    for path in (link, *(menu / name for name in _IN_MENU)):
        path.unlink(missing_ok=True)
    return found


def main(arguments: list[str]) -> int:
    if arguments == ["on"]:
        print("Verity will start without a window when you log in to Windows. To stop or start it "
              f"yourself, use Stop Verity RAG and Start Verity RAG in the Start menu.\n{turn_on()}")
    elif arguments == ["off"]:
        turn_off()
        print("Verity will no longer start by itself.")
    else:
        print("Choose one:  python -m scripts.autostart on   or   off")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
