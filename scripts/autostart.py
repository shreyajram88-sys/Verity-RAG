"""Start Verity by itself when you log in to Windows, or stop doing so.

    .\\.venv\\Scripts\\python.exe -m scripts.autostart on
    .\\.venv\\Scripts\\python.exe -m scripts.autostart off

It adds one shortcut to your Startup folder. Verity then opens in a minimised window.
"""

import os
import subprocess
import sys
from pathlib import Path

from src.config import PROJECT_ROOT

STARTUP = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup"
_NAME = "Verity RAG.lnk"
_MAKE = """
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:VERITY_LINK)
$link.TargetPath = $env:VERITY_PYTHON
$link.Arguments = '-m scripts.start --at-login'
$link.WorkingDirectory = $env:VERITY_FOLDER
$link.WindowStyle = 7
$link.Description = 'Starts Verity RAG when you log in'
$link.Save()
"""


def turn_on(folder: Path = STARTUP) -> Path:
    link = folder / _NAME
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", _MAKE], check=True,
        env={**os.environ, "VERITY_LINK": str(link), "VERITY_FOLDER": str(PROJECT_ROOT),
             "VERITY_PYTHON": str(PROJECT_ROOT / ".venv" / "Scripts" / "python.exe")})
    return link


def turn_off(folder: Path = STARTUP) -> bool:
    link = folder / _NAME
    found = link.exists()
    link.unlink(missing_ok=True)
    return found


def main(arguments: list[str]) -> int:
    if arguments == ["on"]:
        print(f"Verity will start when you log in to Windows.\n{turn_on()}")
    elif arguments == ["off"]:
        turn_off()
        print("Verity will no longer start by itself.")
    else:
        print("Choose one:  python -m scripts.autostart on   or   off")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
