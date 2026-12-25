"""Check that everything is ready, start Verity RAG and open it in the browser.

    .\\.venv\\Scripts\\python.exe -m scripts.start

Press Ctrl+C in this window to stop it. `--at-login` is for starting with Windows: it waits
for other programs to be ready and does not open the browser. scripts.autostart sets that up.
"""

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from importlib.util import find_spec

import httpx

from src.api.__main__ import main as serve, missing_models
from src.config import Settings, get_settings

_PACKAGES = ("torch", "docling", "sentence_transformers", "fastembed", "qdrant_client", "rapidocr",
             "onnxruntime", "fastapi", "uvicorn", "multipart", "pymupdf", "psutil")


def already_running(url: str) -> bool:
    try:
        return "vector_store" in httpx.get(f"{url}/health", timeout=5).json()
    except (httpx.HTTPError, ValueError):
        return False


def port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


def installed_models(settings: Settings) -> list[str] | None:
    """The language models Ollama has, or None when it is not running."""
    try:
        reply = httpx.get(f"{settings.ollama_url}/api/tags", timeout=5)
        return [model["name"] for model in reply.json()["models"]]
    except (httpx.HTTPError, ValueError, KeyError):
        return None


def start_ollama(settings: Settings, wait: float = 30) -> list[str] | None:
    program = shutil.which("ollama")
    if not program:
        return None
    print("Starting Ollama…")
    subprocess.Popen([program, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     env={**os.environ, "OLLAMA_NO_CLOUD": "1"},
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    end = time.time() + wait
    while time.time() < end:
        if (models := installed_models(settings)) is not None:
            return models
        time.sleep(0.5)
    return None


def problem(settings: Settings) -> str | None:
    """What has to be fixed before the app can start, in plain words."""
    absent = [name for name in _PACKAGES if find_spec(name) is None]
    if absent:
        return (f"Some Python packages are missing ({', '.join(absent)}). Run:\n"
                "  .\\.venv\\Scripts\\python.exe -m pip install -r requirements.lock.txt")
    if not port_is_free(settings.api_port):
        return (f"Another program is using port {settings.api_port}. Close it, or put "
                "API_PORT=8001 in a file named .env in this folder.")
    models = installed_models(settings)
    if models is None:
        models = start_ollama(settings)
    if models is None:
        return "Ollama is not running. Install it from https://ollama.com, open it, and try again."
    if settings.llm_model not in models and f"{settings.llm_model}:latest" not in models:
        return f"The language model is missing. Run:\n  ollama pull {settings.llm_model}"
    return None


def _open_when_ready(url: str) -> None:
    for _ in range(600):
        if already_running(url):
            print(f"\nVerity RAG is ready at {url}  (press Ctrl+C here to stop it)\n")
            webbrowser.open(url)
            return
        time.sleep(1)


def main(arguments: list[str]) -> int:
    at_login = "--at-login" in arguments
    settings = get_settings()
    url = f"http://127.0.0.1:{settings.api_port}"
    if already_running(url):
        print(f"Verity RAG is already running at {url}")
        if not at_login:
            webbrowser.open(url)
        return 0
    stop = problem(settings)
    for _ in range(20 if at_login else 0):  # Windows may still be starting other programs
        if stop is None:
            break
        time.sleep(15)
        stop = problem(settings)
    if stop:
        print(stop)
        if at_login:
            input("\nVerity did not start. Press Enter to close this window.")
        return 1
    if missing := missing_models(settings):
        print(f"First start: these models will be downloaded once ({', '.join(missing)}).")
    print("Starting Verity RAG. This takes about 20 seconds…")
    if at_login:
        print("Keep this window open: closing it stops Verity and the public link.")
    else:
        threading.Thread(target=_open_when_ready, args=(url,), daemon=True).start()
    serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
