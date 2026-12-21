"""Ingestion jobs in SQLite, shared by the API and the worker process.

queued -> parsing (worker) -> parsed -> indexing (API) -> ready, or failed.
"""

import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

MAX_ATTEMPTS = 3
ACTIVE = ("queued", "parsing", "parsed", "indexing")

_SCHEMA = """CREATE TABLE IF NOT EXISTS jobs (
    document_id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL,
    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0, folder TEXT, error TEXT, warning TEXT,
    updated REAL NOT NULL)"""


@dataclass(frozen=True)
class Job:
    document_id: str
    name: str
    path: str
    status: str
    attempts: int
    done: int
    total: int
    folder: str | None
    error: str | None
    warning: str | None
    updated: float


class JobStore:
    """Each call opens its own connection, so any thread or process may use it."""

    def __init__(self, database: Path):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self._open() as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(_SCHEMA)

    def _open(self):
        return closing(sqlite3.connect(self.database, timeout=30))

    def _run(self, sql: str, values: tuple = ()) -> list[Job]:
        with self._open() as db, db:
            return [Job(*row) for row in db.execute(sql, values).fetchall()]

    def create(self, document_id: str, name: str, path: Path, status: str = "queued") -> None:
        self._run("INSERT OR REPLACE INTO jobs (document_id, name, path, status, updated) "
                  "VALUES (?, ?, ?, ?, ?)", (document_id, name, str(path), status, time.time()))

    def get(self, document_id: str) -> Job | None:
        found = self._run("SELECT * FROM jobs WHERE document_id = ?", (document_id,))
        return found[0] if found else None

    def all(self) -> list[Job]:
        return self._run("SELECT * FROM jobs ORDER BY updated DESC")

    def waiting(self) -> int:
        return sum(job.status in ("queued", "parsing") for job in self.all())

    def update(self, document_id: str, **fields) -> None:
        fields["updated"] = time.time()
        names = ", ".join(f"{name} = ?" for name in fields)
        self._run(f"UPDATE jobs SET {names} WHERE document_id = ?",
                  (*fields.values(), document_id))

    def _take(self, status: str, new_status: str, counts: int) -> Job | None:
        """Move the oldest job between states in one statement, so it is claimed once."""
        found = self._run(
            "UPDATE jobs SET status = ?, attempts = attempts + ?, updated = ? "
            "WHERE document_id = (SELECT document_id FROM jobs WHERE status = ? "
            "ORDER BY updated LIMIT 1) RETURNING *", (new_status, counts, time.time(), status))
        return found[0] if found else None

    def claim(self) -> Job | None:
        return self._take("queued", "parsing", 1)

    def claim_parsed(self) -> Job | None:
        return self._take("parsed", "indexing", 0)

    def requeue_interrupted(self, running: str = "parsing", waiting: str = "queued") -> None:
        """Jobs left mid-way by a process that stopped. Called when that process starts."""
        self._run("UPDATE jobs SET status = 'failed', error = 'gave up after repeated crashes' "
                  "WHERE status = ? AND attempts >= ?", (running, MAX_ATTEMPTS))
        self._run("UPDATE jobs SET status = ? WHERE status = ?", (waiting, running))

    def delete(self, document_id: str) -> None:
        self._run("DELETE FROM jobs WHERE document_id = ?", (document_id,))
