"""Indexing must deduplicate, replace atomically and leave no orphans."""

import json
import re
import zlib

import pytest
from qdrant_client import QdrantClient

from src.retriever.encoders import normalise
from src.retriever.index import Index


class WordEncoder:
    """Stands in for the models: one dimension per hashed word."""

    size = 64

    def _ids(self, text):
        return [zlib.crc32(w.encode()) % self.size for w in re.findall(r"\w+", text.lower())]

    def dense(self, texts, query=False):
        return [[float(i in self._ids(t)) + 0.001 for i in range(self.size)] for t in texts]

    def sparse(self, texts, query=False):
        return [(sorted(set(self._ids(t))), [1.0] * len(set(self._ids(t)))) for t in texts]


class LastWordReranker:
    """Prefers the passage ending in the query's last word, to show reranking is applied."""

    def scores(self, query, texts):
        return [float(t.split()[-1] == query.split()[-1]) for t in texts]


def processed(folder, document_id, texts, cells=()):
    folder.mkdir(parents=True, exist_ok=True)
    chunks = [{"chunk_id": f"{document_id}-p{n:04}-000", "document_id": document_id, "page": n,
               "printed_page": n + 30, "type": "text", "basis": None, "section": None,
               "unit": None, "source": "text_layer", "text": text}
              for n, text in enumerate(texts, 1)]
    (folder / "chunks.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in chunks), encoding="utf-8")
    (folder / "cells.jsonl").write_text(
        "".join(json.dumps({"document_id": document_id, **c}) + "\n" for c in cells),
        encoding="utf-8")
    return folder


CELL = {"page": 1, "printed_page": 31, "table_id": "p1-t1", "basis": None, "section": "",
        "row": "Revenue", "column": "2026", "value": "1,78,650", "number": "178650",
        "unit": "crore", "reliable": True, "verified": True}


@pytest.fixture
def index(tmp_path):
    client = QdrantClient(path=str(tmp_path / "qdrant"))
    built = Index(client, tmp_path / "verity.db", WordEncoder(), LastWordReranker())
    yield built
    built.close()


def points(index):
    return index.client.count(index.collection).count


def test_same_content_is_indexed_once(index, tmp_path):
    folder = processed(tmp_path / "a", "doc1", ["revenue grew", "the board met"], [CELL])
    first = index.add(folder, "report.pdf")
    second = index.add(folder, "report-copy.pdf")
    assert (first.skipped, second.skipped) == (False, True)
    assert points(index) == 2
    assert len(index.cells("doc1")) == 1


def test_reindex_replaces_without_orphans(index, tmp_path):
    index.add(processed(tmp_path / "a", "doc1", ["alpha", "beta", "gamma"], [CELL]), "r.pdf")
    index.add(processed(tmp_path / "b", "doc1", ["delta only"]), "r.pdf")
    assert points(index) == 1
    assert index.cells("doc1") == []
    assert [h.text for h in index.search("alpha delta", mode="hybrid")] == ["delta only"]


def test_delete_removes_points_cells_and_results(index, tmp_path):
    index.add(processed(tmp_path / "a", "doc1", ["alpha"], [CELL]), "a.pdf")
    index.add(processed(tmp_path / "b", "doc2", ["beta"]), "b.pdf")
    index.delete("doc1")
    assert points(index) == 1
    assert index.cells("doc1") == []
    assert {h.document_id for h in index.search("alpha beta", mode="hybrid")} == {"doc2"}


def test_a_crash_before_activation_leaves_the_old_version_live(index, tmp_path, monkeypatch):
    index.add(processed(tmp_path / "a", "doc1", ["old text"]), "r.pdf")

    def crash(*args, **kwargs):
        raise RuntimeError("power cut")

    monkeypatch.setattr(index, "_activate", crash)
    with pytest.raises(RuntimeError):
        index.add(processed(tmp_path / "b", "doc1", ["new text"]), "r.pdf")
    assert [h.text for h in index.search("text", mode="hybrid")] == ["old text"]

    monkeypatch.undo()
    index.add(tmp_path / "b", "r.pdf")
    assert [h.text for h in index.search("text", mode="hybrid")] == ["new text"]
    assert points(index) == 1


@pytest.mark.parametrize("mode", ["dense", "sparse", "hybrid", "rerank"])
def test_every_mode_returns_page_provenance(index, tmp_path, mode):
    index.add(processed(tmp_path / "a", "doc1", ["revenue was high", "board met in April"]), "r.pdf")
    best = index.search("revenue", mode=mode)[0]
    assert (best.page, best.printed_page, best.document_id) == (1, 31, "doc1")


def test_reranker_order_wins(index, tmp_path):
    index.add(processed(tmp_path / "a", "doc1", ["dividend dividend paid", "paid as dividend"]), "r.pdf")
    assert index.search("final dividend", mode="rerank")[0].page == 2


def test_empty_index_returns_nothing(index):
    assert index.search("anything") == []


@pytest.mark.parametrize("raw, expected", [
    ("Revenue was ₹1,62,990 crore", "Revenue was ₹162990 crore"),
    ("FY26 and FY 2025", "fiscal 2026 and fiscal 2025"),
    ("pages 1, 2", "pages 1, 2"),
])
def test_text_is_normalised_for_keyword_search(raw, expected):
    assert normalise(raw) == expected


STATEMENT = "Consolidated Statement of Profit and Loss\nTotal | 5"


def statement_corpus(folder):
    """Chatty pages that repeat the query word, and two terse statements that do not."""
    texts = ["revenue revenue revenue grew"] * 6 + [STATEMENT, STATEMENT.replace("Consolidated", "Standalone")]
    processed(folder, "doc1", texts)
    chunks = [json.loads(x) for x in (folder / "chunks.jsonl").read_text().splitlines()]
    for chunk, basis in zip(chunks[-2:], ("consolidated", "standalone")):
        chunk.update(type="table", basis=basis)
    for number, chunk in enumerate(chunks, 1):
        chunk["chunk_id"] = f"doc1-p{number:04}-000"
    (folder / "chunks.jsonl").write_text("".join(json.dumps(c) + "\n" for c in chunks))
    return folder


@pytest.mark.parametrize("question, page", [
    ("what was revenue", 7),
    ("what was standalone revenue", 8),
])
def test_figure_questions_surface_the_primary_statement(index, tmp_path, question, page):
    index.add(statement_corpus(tmp_path / "a"), "r.pdf")
    assert page in [h.page for h in index.search(question, mode="hybrid", limit=3)]


def test_other_questions_get_no_statement_preference(index, tmp_path):
    index.add(statement_corpus(tmp_path / "a"), "r.pdf")
    found = [h.page for h in index.search("who grew", mode="hybrid", limit=3)]
    assert not {7, 8} & set(found)


def test_naming_a_statement_line_item_counts_as_a_figure_question(index, tmp_path):
    """"Property, plant and equipment" is in no keyword list, only on the statement itself."""
    folder = statement_corpus(tmp_path / "a")
    line = {**CELL, "page": 7, "row": "Property, plant and equipment"}
    other = {**CELL, "page": 1, "row": "Attendance record"}
    (folder / "cells.jsonl").write_text(
        "".join(json.dumps({"document_id": "doc1", **c}) + "\n" for c in (line, other)))
    index.add(folder, "r.pdf")
    assert index.bases("How much property, plant and equipment was there?") == ["consolidated"]
    assert index.bases("standalone property plant and equipment") == ["standalone"]
    assert index.bases("What is the attendance record?") == []


def test_the_reporting_company_is_the_most_named_one(index, tmp_path):
    folder = processed(tmp_path / "a", "doc1", [
        "Acme Widgets Limited grew. Acme Widgets Limited paid.", "Beta Limited is a supplier."])
    index.add(folder, "r.pdf")
    assert index.subject() == "Acme Widgets Limited"
