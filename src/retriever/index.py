"""Hybrid search over ingested documents.

Qdrant holds one dense and one BM25 vector per chunk. SQLite records which
version of each document is live, plus its table figures. A new version is
written first, switched on in one transaction, and only then is the old one
removed, so a search never sees half a document.
"""

import hashlib
import json
import re
import sqlite3
import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from qdrant_client import QdrantClient, models

from src.retriever.statements import is_statement, line_item, wanted_bases

_INDEX_VERSION = b"5"
_COMPANY = re.compile(r"\b((?:[A-Z][A-Za-z&]+ ){0,3}[A-Z][A-Za-z&]+ Limited)\b")  # change when the stored payload changes, to force a re-index

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    document_id TEXT PRIMARY KEY, version TEXT NOT NULL, name TEXT NOT NULL,
    chunks INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS cells (
    document_id TEXT NOT NULL, page INTEGER NOT NULL, printed_page INTEGER, table_id TEXT,
    basis TEXT, section TEXT, row TEXT, "column" TEXT, value TEXT, number TEXT, unit TEXT,
    reliable INTEGER, verified INTEGER);
CREATE INDEX IF NOT EXISTS cells_by_page ON cells (document_id, page);
CREATE TABLE IF NOT EXISTS subjects (document_id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS statement_pages (document_id TEXT NOT NULL, page INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS line_items (document_id TEXT NOT NULL, item TEXT NOT NULL);
"""
_CELL_FIELDS = ("document_id", "page", "printed_page", "table_id", "basis", "section", "row",
                "column", "value", "number", "unit", "reliable", "verified")


@dataclass(frozen=True)
class Added:
    document_id: str
    version: str
    chunks: int
    skipped: bool


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    document_id: str
    page: int
    printed_page: int | None
    type: str
    basis: str | None
    section: str | None
    text: str
    score: float


def _match(key: str, value: str) -> models.FieldCondition:
    return models.FieldCondition(key=key, match=models.MatchValue(value=value))


def _read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class Index:
    def __init__(self, client: QdrantClient, database: Path, encoder, reranker=None,
                 collection: str = "chunks"):
        self.client, self.encoder, self.reranker = client, encoder, reranker
        self.collection = collection
        Path(database).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(database)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(_SCHEMA)
        if not client.collection_exists(collection):
            client.create_collection(
                collection,
                vectors_config={"dense": models.VectorParams(
                    size=encoder.size, distance=models.Distance.COSINE)},
                sparse_vectors_config={"bm25": models.SparseVectorParams(
                    modifier=models.Modifier.IDF)})

    def close(self) -> None:
        self.db.close()
        self.client.close()

    def _live(self) -> dict[str, str]:
        return dict(self.db.execute("SELECT document_id, version FROM documents"))

    def add(self, folder: Path, name: str) -> Added:
        """Index one ingestion output folder. The same content is indexed only once."""
        source = (Path(folder) / "chunks.jsonl").read_bytes()
        chunks = _read(Path(folder) / "chunks.jsonl")
        if not chunks:
            raise ValueError("there is nothing to index")
        document_id = chunks[0]["document_id"]
        version = hashlib.sha256(_INDEX_VERSION + source).hexdigest()[:12]
        if self._live().get(document_id) == version:
            return Added(document_id, version, len(chunks), skipped=True)

        self._remove_points(document_id, keep=self._live().get(document_id))  # leftovers
        texts = [c["text"] for c in chunks]
        dense, sparse = self.encoder.dense(texts), self.encoder.sparse(texts)
        points = [models.PointStruct(
            id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{c['chunk_id']}@{version}")),
            payload={**c, "version": version, "statement": is_statement(c)},
            vector={"dense": d, "bm25": models.SparseVector(indices=s[0], values=s[1])},
        ) for c, d, s in zip(chunks, dense, sparse)]
        for start in range(0, len(points), 128):
            self.client.upsert(self.collection, points=points[start:start + 128])

        cells = _read(Path(folder) / "cells.jsonl")
        pages = {c["page"] for c in chunks if is_statement(c)}
        items = {item for c in cells if c["page"] in pages and (item := line_item(c["row"]))}
        self._activate(document_id, version, name, len(chunks), cells, items, pages)
        self._remember_subject(document_id, texts)
        self._remove_points(document_id, keep=version)
        return Added(document_id, version, len(chunks), skipped=False)

    def _activate(self, document_id: str, version: str, name: str, count: int,
                  cells: list[dict], line_items: set[str], statements: set[int]) -> None:
        columns = ", ".join(f'"{f}"' for f in _CELL_FIELDS)
        marks = ", ".join("?" * len(_CELL_FIELDS))
        with self.db:  # one transaction
            self.db.execute("DELETE FROM cells WHERE document_id = ?", (document_id,))
            self.db.execute("DELETE FROM line_items WHERE document_id = ?", (document_id,))
            self.db.execute("DELETE FROM statement_pages WHERE document_id = ?", (document_id,))
            self.db.executemany("INSERT INTO statement_pages VALUES (?, ?)",
                                [(document_id, page) for page in sorted(statements)])
            self.db.executemany("INSERT INTO line_items VALUES (?, ?)",
                                [(document_id, item) for item in sorted(line_items)])
            self.db.execute("INSERT OR REPLACE INTO documents VALUES (?, ?, ?, ?)",
                            (document_id, version, name, count))
            self.db.executemany(f"INSERT INTO cells ({columns}) VALUES ({marks})",
                                [tuple(c.get(f) for f in _CELL_FIELDS) for c in cells])

    def _remove_points(self, document_id: str, keep: str | None) -> None:
        self.client.delete(self.collection, points_selector=models.FilterSelector(
            filter=models.Filter(
                must=[_match("document_id", document_id)],
                must_not=[_match("version", keep)] if keep else None)))

    def documents(self) -> list[dict]:
        rows = self.db.execute("SELECT document_id, name, chunks FROM documents ORDER BY name")
        return [{"document_id": d, "name": n, "chunks": c} for d, n, c in rows]

    def delete(self, document_id: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM cells WHERE document_id = ?", (document_id,))
            self.db.execute("DELETE FROM documents WHERE document_id = ?", (document_id,))
            self.db.execute("DELETE FROM subjects WHERE document_id = ?", (document_id,))
            self.db.execute("DELETE FROM statement_pages WHERE document_id = ?", (document_id,))
            self.db.execute("DELETE FROM line_items WHERE document_id = ?", (document_id,))
        self._remove_points(document_id, keep=None)

    def cells(self, document_id: str, page: int | None = None) -> list[dict]:
        query = "SELECT * FROM cells WHERE document_id = ?"
        values: list = [document_id]
        if page is not None:
            query, values = query + " AND page = ?", [*values, page]
        rows = self.db.execute(query, values)
        names = [column[0] for column in rows.description]
        return [dict(zip(names, row)) for row in rows]

    def page_cells(self, pages: list[tuple[str, int]]) -> list[dict]:
        """Table figures on the given (document, page) pairs."""
        return [cell for document_id, page in dict.fromkeys(pages)
                for cell in self.cells(document_id, page)]

    def all_cells(self, documents: list[str] | None = None) -> list[dict]:
        rows = self.db.execute("SELECT * FROM cells ORDER BY page, rowid")
        names = [column[0] for column in rows.description]
        return [dict(zip(names, row)) for row in rows
                if documents is None or row[0] in documents]

    def statement_cells(self, documents: list[str] | None = None) -> list[dict]:
        """Table figures on the primary statements, the only ones used for calculation."""
        rows = self.db.execute(
            "SELECT c.* FROM cells c JOIN statement_pages s "
            "ON c.document_id = s.document_id AND c.page = s.page ORDER BY c.page, c.rowid")
        names = [column[0] for column in rows.description]
        return [dict(zip(names, row)) for row in rows
                if documents is None or row[0] in documents]

    def _remember_subject(self, document_id: str, texts: list[str]) -> None:
        """The reporting company: the "... Limited" the document names most."""
        names = Counter(name.removeprefix("The ") for text in texts
                        for name in _COMPANY.findall(text))
        with self.db:
            self.db.execute("DELETE FROM subjects WHERE document_id = ?", (document_id,))
            if names:
                self.db.execute("INSERT INTO subjects VALUES (?, ?)",
                                (document_id, names.most_common(1)[0][0]))

    def subject(self, documents: list[str] | None = None) -> str | None:
        rows = self.db.execute("SELECT document_id, name FROM subjects")
        found = {d: n for d, n in rows}
        searched = self._live() if documents is None else documents
        names = {found.get(d) for d in searched}
        # Only when every document searched is about the same company.
        return names.pop() if len(names) == 1 else None

    def bases(self, question: str, documents: list[str] | None = None) -> list[str]:
        """Which primary statements (if any) should get extra weight for this question."""
        rows = self.db.execute("SELECT document_id, item FROM line_items")
        items = {item for d, item in rows if documents is None or d in documents}
        return wanted_bases(question, items)

    def search(self, query: str, mode: str = "hybrid", limit: int = 10, candidates: int = 40,
               documents: list[str] | None = None, prefer_statements: bool = True) -> list[Hit]:
        """`mode` is dense, sparse, hybrid (RRF) or rerank (hybrid, then cross-encoder)."""
        if mode not in ("dense", "sparse", "hybrid", "rerank"):
            raise ValueError(f"unknown search mode: {mode}")
        live = {d: v for d, v in self._live().items() if documents is None or d in documents}
        if not live or not query.strip():
            return []
        only_live = models.Filter(should=[
            models.Filter(must=[_match("document_id", d), _match("version", v)])
            for d, v in live.items()])
        wanted = max(limit, candidates) if mode == "rerank" else limit

        def dense():
            return self.encoder.dense([query], query=True)[0]

        def sparse():
            indices, values = self.encoder.sparse([query], query=True)[0]
            return models.SparseVector(indices=indices, values=values)

        if mode in ("dense", "sparse"):
            result = self.client.query_points(
                self.collection, query=dense() if mode == "dense" else sparse(),
                using="dense" if mode == "dense" else "bm25",
                query_filter=only_live, limit=wanted)
        else:
            vectors = ((dense(), "dense"), (sparse(), "bm25"))
            prefetch = [models.Prefetch(query=vector, using=using, filter=only_live,
                                        limit=max(wanted, candidates))
                        for vector, using in vectors]
            bases = self.bases(query, documents) if prefer_statements else []
            if bases:  # primary statements compete in their own two rankings as well
                statements = models.Filter(must=[
                    only_live,
                    models.FieldCondition(key="statement", match=models.MatchValue(value=True)),
                    models.FieldCondition(key="basis", match=models.MatchAny(any=bases))])
                prefetch += [models.Prefetch(query=vector, using=using, filter=statements,
                                             limit=10) for vector, using in vectors]
            result = self.client.query_points(
                self.collection, prefetch=prefetch,
                query=models.FusionQuery(fusion=models.Fusion.RRF), limit=wanted)

        fields = ("chunk_id", "document_id", "page", "printed_page", "type", "basis",
                  "section", "text")
        hits = [Hit(**{f: p.payload[f] for f in fields}, score=p.score) for p in result.points]
        if mode == "rerank" and self.reranker and hits:
            scores = self.reranker.scores(query, [h.text for h in hits])
            hits = sorted((Hit(**{**h.__dict__, "score": s}) for h, s in zip(hits, scores)),
                          key=lambda h: h.score, reverse=True)
        return hits[:limit]


def open_index(rerank: bool = True) -> Index:
    """The index described by the application settings."""
    from src.config import get_settings
    from src.retriever.encoders import LocalEncoder, LocalReranker

    settings = get_settings()
    client = (QdrantClient(url=settings.qdrant_url) if settings.qdrant_mode == "server"
              else QdrantClient(path=str(settings.qdrant_path)))
    return Index(client, settings.database_path, LocalEncoder(settings.embedding_model, settings.data_dir / "models"),
                 LocalReranker(settings.reranker_model) if rerank else None)
