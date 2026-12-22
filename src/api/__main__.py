"""Start the API and its worker:  .\\.venv\\Scripts\\python.exe -m src.api

`python -m scripts.start` does the same after checking that everything is ready.
"""

import logging
import os
from pathlib import Path

from src.config import Settings, get_settings


def models_folder() -> Path:
    """Where Hugging Face keeps downloaded models."""
    if folder := os.environ.get("HF_HUB_CACHE"):
        return Path(folder)
    home = os.environ.get("HF_HOME")
    return (Path(home) if home else Path.home() / ".cache" / "huggingface") / "hub"


def missing_models(settings: Settings) -> list[str]:
    needed = (settings.embedding_model, "docling-project/docling-layout-heron",
              "docling-project/docling-models")
    missing = [name for name in needed if not any(
        (models_folder() / f"models--{name.replace('/', '--')}" / "snapshots").glob("*/*"))]
    if not any((settings.data_dir / "models").glob("models--Qdrant--bm25/snapshots/*/*")):
        missing.append("Qdrant/bm25")
    return missing


def stay_offline(settings: Settings) -> bool:
    """Once the models are here, never contact Hugging Face again."""
    if missing_models(settings):
        return False
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    return True


def stay_awake() -> None:
    """Ask Windows not to sleep while this runs. Closing the lid still puts it to sleep."""
    if os.name == "nt":
        import ctypes

        continuous, system_required = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(continuous | system_required)


def main() -> None:
    settings = get_settings()
    if settings.public_url:
        stay_awake()  # other devices cannot reach a sleeping computer
    stay_offline(settings)  # read by the libraries when they are imported, so it comes first

    import uvicorn

    from src.api.app import create_app
    from src.api.logs import setup_logs

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    setup_logs(settings, "verity")
    uvicorn.run(create_app(settings), host="127.0.0.1", port=settings.api_port)


if __name__ == "__main__":
    main()
