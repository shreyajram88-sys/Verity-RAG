"""Check that everything is ready, start Verity RAG and open it in the browser.

    .\\.venv\\Scripts\\python.exe -m scripts.start

Press Ctrl+C in this window to stop it. `--at-login` is for starting with Windows: it waits
for other programs to be ready and does not open the browser. `--hidden` does the same without a
window to read or close: scripts.background uses it.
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
_ollama: subprocess.Popen | None = None  # the Ollama this program started, if it did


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
    global _ollama
    program = shutil.which("ollama")
    if not program:
        return None
    if _ollama is None or _ollama.poll() is not None:
        print("Starting Ollama…")
        _ollama = subprocess.Popen(
            [program, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={**os.environ, "OLLAMA_NO_CLOUD": "1"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    end = time.time() + wait
    while time.time() < end:
        if (models := installed_models(settings)) is not None:
            return models
        time.sleep(0.5)
    return None


def graphics_memory(settings: Settings) -> int | None:
    """Load the language model and tell how much of it is on the graphics card, in bytes."""
    model = settings.llm_model
    try:
        httpx.post(f"{settings.ollama_url}/api/generate", timeout=180, json={
            "model": model, "options": {"num_ctx": settings.llm_num_ctx}}).raise_for_status()
        loaded = httpx.get(f"{settings.ollama_url}/api/ps", timeout=5).json()["models"]
        return next((m["size_vram"] for m in loaded if m["name"] in (model, f"{model}:latest")), None)
    except (httpx.HTTPError, ValueError, KeyError):
        return None


def unload_model(settings: Settings) -> None:
    try:
        httpx.post(f"{settings.ollama_url}/api/generate", timeout=30,
                   json={"model": settings.llm_model, "keep_alive": 0})
    except httpx.HTTPError:
        pass


def use_graphics_card(settings: Settings, tries: int = 6) -> bool:
    """Restart Ollama if it missed the graphics card, which makes answers about ten times slower.

    It looks for the card only when it starts, and misses it if it is being updated just then.
    """
    if shutil.which("nvidia-smi") is None:
        return False
    for attempt in range(tries + 1):
        memory = graphics_memory(settings)
        if memory is None or memory > 0:
            return bool(memory)
        if _ollama is None or _ollama.poll() is not None:
            break
        if attempt == tries:
            break
        if attempt:
            time.sleep(60)  # an update takes a few minutes; until then it still answers, slowly
        print("Ollama did not find the graphics card. Restarting it…")
        unload_model(settings)
        _ollama.terminate()
        _ollama.wait(timeout=30)
        time.sleep(3)
        if installed_models(settings) is None:  # Ollama's own app may have started it already
            start_ollama(settings, wait=120)
    print("Ollama is not using the graphics card, so answers will be slow. Close Ollama from its "
          "icon near the clock, then open it again.")
    return False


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
    hidden = "--hidden" in arguments
    at_login = hidden or "--at-login" in arguments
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
        if at_login and not hidden:
            input("\nVerity did not start. Press Enter to close this window.")
        return 1
    if missing := missing_models(settings):
        print(f"First start: these models will be downloaded once ({', '.join(missing)}).")
    print("Starting Verity RAG. This takes about 20 seconds…")
    if hidden:
        print("To stop it, open Stop Verity RAG from the Start menu.")
    elif at_login:
        print("Keep this window open: closing it stops Verity and the public link.")
    else:
        threading.Thread(target=_open_when_ready, args=(url,), daemon=True).start()
    threading.Thread(target=use_graphics_card, args=(settings,), daemon=True).start()
    serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
