"""Past questions and their answers, kept even when the PDF is deleted."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

_SCHEMA = """CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, asked_at TEXT NOT NULL, question TEXT NOT NULL,
    documents TEXT NOT NULL, answer TEXT NOT NULL)"""


class History:
    def __init__(self, database: Path):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self._run(_SCHEMA)

    def _run(self, sql: str, values: tuple = ()):
        with closing(sqlite3.connect(self.database, timeout=30)) as db, db:
            cursor = db.execute(sql, values)
            return cursor.fetchall(), cursor.lastrowid

    def add(self, question: str, documents: list[dict], answer: dict) -> int:
        asked_at = datetime.now().astimezone().isoformat(timespec="seconds")
        _, row = self._run(
            "INSERT INTO history (asked_at, question, documents, answer) VALUES (?, ?, ?, ?)",
            (asked_at, question, json.dumps(documents, ensure_ascii=False),
             json.dumps(answer, ensure_ascii=False)))
        return row

    def all(self, limit: int = 200) -> list[dict]:
        rows, _ = self._run("SELECT id, asked_at, question, documents FROM history "
                            "ORDER BY id DESC LIMIT ?", (limit,))
        return [{"id": i, "asked_at": at, "question": q, "documents": json.loads(d)}
                for i, at, q, d in rows]

    def get(self, entry_id: int) -> dict | None:
        rows, _ = self._run("SELECT id, asked_at, question, documents, answer FROM history "
                            "WHERE id = ?", (entry_id,))
        if not rows:
            return None
        i, at, question, documents, answer = rows[0]
        return {"id": i, "asked_at": at, "question": question,
                "documents": json.loads(documents), **json.loads(answer)}

    def delete(self, entry_id: int | None = None) -> None:
        """One entry, or everything when no id is given."""
        if entry_id is None:
            self._run("DELETE FROM history")
        else:
            self._run("DELETE FROM history WHERE id = ?", (entry_id,))
