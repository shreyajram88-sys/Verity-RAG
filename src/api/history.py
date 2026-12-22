"""Chats and their questions, kept even when the PDFs they used are deleted."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, asked_at TEXT NOT NULL, question TEXT NOT NULL,
    documents TEXT NOT NULL, answer TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chats (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
    selected TEXT NOT NULL DEFAULT '[]');
"""


def _entry(row: tuple) -> dict:
    entry_id, asked_at, question, documents, answer = row
    return {"id": entry_id, "asked_at": asked_at, "question": question,
            "documents": json.loads(documents), **json.loads(answer)}


class History:
    def __init__(self, database: Path):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self._open() as db, db:
            db.executescript(_SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            if "chat_id" not in [column[1] for column in db.execute("PRAGMA table_info(history)")]:
                self._adopt_older_questions(db)

    @staticmethod
    def _adopt_older_questions(db: sqlite3.Connection) -> None:
        """Questions saved before chats existed each become a chat of their own."""
        db.execute("ALTER TABLE history ADD COLUMN chat_id INTEGER")
        for entry_id, question in db.execute("SELECT id, question FROM history ORDER BY id").fetchall():
            chat = db.execute("INSERT INTO chats (title) VALUES (?)", (question,)).lastrowid
            db.execute("UPDATE history SET chat_id = ? WHERE id = ?", (chat, entry_id))

    def _open(self):
        return closing(sqlite3.connect(self.database, timeout=30))

    def _read(self, sql: str, values: tuple = ()) -> list[tuple]:
        with self._open() as db:
            return db.execute(sql, values).fetchall()

    def add(self, question: str, documents: list[dict], answer: dict, chat_id: int | None = None,
            selected: list[str] | None = None) -> tuple[int, int]:
        """Save a question in a chat, starting one if needed. Returns (question id, chat id)."""
        asked_at = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._open() as db, db:
            known = db.execute("SELECT 1 FROM chats WHERE id = ?", (chat_id,)).fetchone()
            if not known:
                chat_id = db.execute("INSERT INTO chats (title) VALUES (?)", (question,)).lastrowid
            db.execute("UPDATE chats SET selected = ? WHERE id = ?",
                       (json.dumps(selected or []), chat_id))
            entry_id = db.execute(
                "INSERT INTO history (asked_at, question, documents, answer, chat_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (asked_at, question, json.dumps(documents, ensure_ascii=False),
                 json.dumps(answer, ensure_ascii=False), chat_id)).lastrowid
        return entry_id, chat_id

    def chats(self, limit: int = 200) -> list[dict]:
        """Every chat, the most recently used first."""
        rows = self._read(
            "SELECT c.id, c.title, c.selected, COUNT(h.id), MAX(h.id) AS latest FROM chats c "
            "JOIN history h ON h.chat_id = c.id GROUP BY c.id ORDER BY latest DESC LIMIT ?", (limit,))
        when = dict(self._read("SELECT id, asked_at FROM history"))
        return [{"id": i, "title": title, "selected": json.loads(selected), "questions": count,
                 "updated_at": when[latest], "documents": self.documents(i)}
                for i, title, selected, count, latest in rows]

    def chat(self, chat_id: int) -> dict | None:
        found = self._read("SELECT title, selected FROM chats WHERE id = ?", (chat_id,))
        if not found:
            return None
        return {"id": chat_id, "title": found[0][0], "selected": json.loads(found[0][1]),
                "documents": self.documents(chat_id), "entries": self._entries(chat_id)}

    def _entries(self, chat_id: int) -> list[dict]:
        return [_entry(row) for row in self._read(
            "SELECT id, asked_at, question, documents, answer FROM history "
            "WHERE chat_id = ? ORDER BY id", (chat_id,))]

    def documents(self, chat_id: int | None = None) -> list[dict]:
        """The PDFs a chat has used (or any chat, when none is given), the latest first."""
        rows = (self._read("SELECT documents FROM history ORDER BY id DESC") if chat_id is None else
                self._read("SELECT documents FROM history WHERE chat_id = ? ORDER BY id DESC",
                           (chat_id,)))
        found = {d["document_id"]: d for (documents,) in rows for d in json.loads(documents)}
        return list(found.values())

    def last_answered(self, chat_id: int) -> list[str]:
        """The PDFs behind the chat's latest answered question."""
        for entry in reversed(self._entries(chat_id)):
            if not entry["abstained"]:
                return [d["document_id"] for d in entry["documents"]]
        return []

    def delete(self, chat_id: int | None = None) -> None:
        """One chat, or everything when no id is given."""
        with self._open() as db, db:
            if chat_id is None:
                db.execute("DELETE FROM history")
                db.execute("DELETE FROM chats")
            else:
                db.execute("DELETE FROM history WHERE chat_id = ?", (chat_id,))
                db.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
