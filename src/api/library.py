"""Which PDFs each account can see: its own, and the ones shared with everyone.

The same file added by two people is read and indexed once. It stays until nobody has it.
"""

import copy
import sqlite3
import time
from contextlib import closing
from pathlib import Path

EVERYONE = 0  # in place of an account's id, for shared PDFs

_SCHEMA = """CREATE TABLE IF NOT EXISTS library (
    user_id INTEGER NOT NULL, document_id TEXT NOT NULL, name TEXT NOT NULL,
    added REAL NOT NULL, PRIMARY KEY (user_id, document_id))"""


class Library:
    def __init__(self, database: Path):
        self.database = Path(database)
        self._run(_SCHEMA)

    def _run(self, sql: str, values: tuple = ()) -> list[tuple]:
        with closing(sqlite3.connect(self.database, timeout=30)) as db, db:
            return db.execute(sql, values).fetchall()

    def add(self, user_id: int, document_id: str, name: str) -> None:
        self._run("INSERT OR IGNORE INTO library VALUES (?, ?, ?, ?)",
                  (user_id, document_id, name, time.time()))

    def remove(self, user_id: int, document_id: str) -> None:
        self._run("DELETE FROM library WHERE user_id = ? AND document_id = ?",
                  (user_id, document_id))

    def names(self, user_id: int) -> dict[str, str]:
        """Every PDF this account can see, by the name it was added under."""
        return dict(self._run("SELECT document_id, name FROM library WHERE user_id IN (?, ?) "
                              "ORDER BY user_id = ?", (EVERYONE, user_id, user_id)))

    def has(self, user_id: int, document_id: str) -> bool:
        return bool(self._run("SELECT 1 FROM library WHERE user_id = ? AND document_id = ?",
                              (user_id, document_id)))

    def added_by(self, user_id: int) -> list[str]:
        return [document_id for (document_id,) in self._run(
            "SELECT document_id FROM library WHERE user_id = ?", (user_id,))]

    def owners(self, document_id: str) -> list[int]:
        return [user_id for (user_id,) in self._run(
            "SELECT user_id FROM library WHERE document_id = ?", (document_id,))]

    def share_unowned(self, documents: list[tuple[str, str]]) -> None:
        """PDFs added before accounts existed, or from the command line, are for everyone."""
        for document_id, name in documents:
            if not self.owners(document_id):
                self.add(EVERYONE, document_id, name)


class Shelf:
    """The search index, limited to some PDFs. Everything the answering code reads passes here."""

    def __init__(self, index, names: dict[str, str]):
        self._index, self._names = index, names

    def _within(self, documents: list[str] | None) -> list[str]:
        return [d for d in (self._names if documents is None else documents) if d in self._names]

    def documents(self) -> list[dict]:
        return [{**d, "name": self._names[d["document_id"]]} for d in self._index.documents()
                if d["document_id"] in self._names]

    def search(self, query: str, documents: list[str] | None = None, **options) -> list:
        allowed = self._within(documents)
        return self._index.search(query, documents=allowed, **options) if allowed else []

    def statement_cells(self, documents: list[str] | None = None) -> list[dict]:
        return self._index.statement_cells(self._within(documents))

    def all_cells(self, documents: list[str] | None = None) -> list[dict]:
        return self._index.all_cells(self._within(documents))

    def page_cells(self, pages: list[tuple[str, int]]) -> list[dict]:
        return self._index.page_cells([(d, page) for d, page in pages if d in self._names])

    def subject(self, documents: list[str] | None = None) -> str | None:
        return self._index.subject(self._within(documents))


def answerer_for(answerer, names: dict[str, str]):
    """The answerer, limited to these PDFs. Unchanged when they are all there is."""
    everything = {d["document_id"]: d["name"] for d in answerer.index.documents()}
    if all(names.get(document_id) == name for document_id, name in everything.items()):
        return answerer
    limited = copy.copy(answerer)
    limited.index = Shelf(answerer.index, names)
    return limited
