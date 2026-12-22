"""One JSON object per line in <data folder>/logs. Questions and answers are never logged."""

import json
import logging
from contextvars import ContextVar
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from src.config import Settings

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_QUIET = ("httpx", "docling", "transformers", "sentence_transformers", "rapidocr", "RapidOCR",
          "uvicorn.access")


class _JsonLines(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created).astimezone().isoformat(
                timespec="milliseconds"),
            "level": record.levelname, "source": record.name, "event": record.getMessage(),
            **getattr(record, "details", {})}
        if "request_id" not in entry and request_id.get():
            entry["request_id"] = request_id.get()
        if record.exc_info:
            entry["error"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def setup_logs(settings: Settings, name: str) -> Path:
    """Write to <name>.jsonl, keeping at most five files of 5 MB. Returns its path.

    Each process needs its own name: Windows cannot rotate a file another process has open.
    """
    folder = settings.data_dir / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.jsonl"
    handler = RotatingFileHandler(path, maxBytes=5_000_000, backupCount=4, encoding="utf-8")
    handler.setFormatter(_JsonLines())
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    for noisy in _QUIET:
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return path


def event(logger: logging.Logger, name: str, **details) -> None:
    logger.info(name, extra={"details": details})
