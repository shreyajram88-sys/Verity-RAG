"""Chunk limits, rejected files, scanned pages and resume."""

import json

import pymupdf
import pytest

from src.ingestion.chunking import pack
from src.ingestion.pipeline import IngestError, ingest


def words(text):
    return len(text.split())


def test_pack_never_exceeds_the_limit_and_loses_nothing():
    blocks = ["alpha beta gamma.", "one " * 120, "Short. " * 40, "omega"]
    chunks = pack(blocks, "Context line", 25, words)
    assert all(words(c) <= 25 and c.startswith("Context line\n") for c in chunks)
    body = " ".join(c.removeprefix("Context line\n") for c in chunks).split()
    assert body == " ".join(blocks).split()


@pytest.mark.parametrize("content", [b"not a pdf at all", b"%PDF-1.7\ngarbage"])
def test_corrupt_files_are_rejected(tmp_path, content):
    path = tmp_path / "bad.pdf"
    path.write_bytes(content)
    with pytest.raises(IngestError):
        ingest(path, tmp_path / "out")


def test_encrypted_and_oversized_files_are_rejected(tmp_path):
    doc = pymupdf.open()
    doc.new_page()
    doc.new_page()
    plain, locked = tmp_path / "plain.pdf", tmp_path / "locked.pdf"
    doc.save(plain)
    doc.save(locked, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    with pytest.raises(IngestError, match="encrypted"):
        ingest(locked, tmp_path / "out")
    with pytest.raises(IngestError, match="pages"):
        ingest(plain, tmp_path / "out", max_pages=1)


def build_pdf(path):
    """Page 1 ruled table, page 2 a picture of text, page 3 blank."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((60, 60), "Consolidated results (In ` crore)", fontsize=14)
    for r, row in enumerate([("Particulars", "2026", "2025"), ("Revenue", "1,78,650", "1,62,990"),
                             ("Net profit", "29,474", "26,750")]):
        for c, value in enumerate(row):
            cell = pymupdf.Rect(60 + c * 150, 80 + r * 24, 210 + c * 150, 104 + r * 24)
            page.draw_rect(cell)
            page.insert_text((cell.x0 + 6, cell.y1 - 8), value, fontsize=11)
    source = pymupdf.open()
    source.new_page().insert_text((60, 100), "Scanned dividend statement", fontsize=28)
    scan = doc.new_page()
    scan.insert_image(scan.rect, pixmap=source[0].get_pixmap(dpi=150))
    doc.new_page()
    doc.save(path)


@pytest.mark.parametrize("marker, unit", [("Balance Sheet (contd.)", "crore"), ("Other table", None)])
def test_continued_statement_keeps_its_unit(tmp_path, marker, unit):
    doc = pymupdf.open()
    for number, title in enumerate(["Balance Sheet (In ` crore)", marker]):
        page = doc.new_page()
        page.insert_text((60, 60), title, fontsize=14)
        for r, row in enumerate([("Particulars", "2026", "2025"),
                                 (f"Line {number}", "52,322", "42,850"),
                                 (f"Other {number}", "10,348", "9,850")]):
            for c, value in enumerate(row):
                cell = pymupdf.Rect(60 + c * 150, 80 + r * 24, 210 + c * 150, 104 + r * 24)
                page.draw_rect(cell)
                page.insert_text((cell.x0 + 6, cell.y1 - 8), value, fontsize=11)
    pdf = tmp_path / "two.pdf"
    doc.save(pdf)

    report = ingest(pdf, tmp_path / "out", batch_size=1)

    units = {c["unit"] for c in read(report.folder, "cells.jsonl") if c["page"] == 2}
    assert units == {unit}


@pytest.mark.parametrize("began, period, caption, unit", [
    ("As at March 31,", "As at March 31,", "(In ` crore)", "crore"),
    ("Reserves and surplus", "Reserves and surplus", "(In ` crore)", "crore"),
    ("Holdings as at", "Holdings as at", "(In %)", "%"),  # the caption above the same headings
    ("As at March 31,", "Holdings", "(In ` crore)", None)])
def test_same_period_columns_on_the_next_page_keep_the_unit(tmp_path, began, period, caption, unit):
    """A table can run on without repeating its unit or saying "(contd.)"."""
    doc = pymupdf.open()
    for number, title in enumerate([f"As at March 31, {caption}", period]):
        page = doc.new_page()
        page.insert_text((60, 60), title, fontsize=14)
        heading = period if number else began
        for r, row in enumerate([("Particulars", f"{heading} 2026", f"{heading} 2025"),
                                 (f"Line {number}", "52,322", "42,850"),
                                 (f"Other {number}", "10,348", "9,850")]):
            for c, value in enumerate(row):
                cell = pymupdf.Rect(60 + c * 160, 80 + r * 24, 220 + c * 160, 104 + r * 24)
                page.draw_rect(cell)
                page.insert_text((cell.x0 + 6, cell.y1 - 8), value, fontsize=9)
    pdf = tmp_path / "run_on.pdf"
    doc.save(pdf)

    report = ingest(pdf, tmp_path / "out", batch_size=1)

    units = {c["unit"] for c in read(report.folder, "cells.jsonl") if c["page"] == 2}
    assert units == {unit}


def test_table_chunks_carry_the_page_title(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((60, 50), "Consolidated Balance Sheet", fontsize=22)
    page.insert_text((60, 76), "Amounts are stated as at the end of each year shown below.",
                     fontsize=9)
    for r, row in enumerate([("Particulars", "2026", "2025"), ("Goodwill", "12,117", "10,106"),
                             ("Loans", "234", "249")]):
        for c, value in enumerate(row):
            cell = pymupdf.Rect(60 + c * 150, 90 + r * 24, 210 + c * 150, 114 + r * 24)
            page.draw_rect(cell)
            page.insert_text((cell.x0 + 6, cell.y1 - 8), value, fontsize=9)
    pdf = tmp_path / "title.pdf"
    doc.save(pdf)

    report = ingest(pdf, tmp_path / "out")

    tables = [c for c in read(report.folder, "chunks.jsonl") if c["type"] == "table"]
    assert tables and all("Consolidated Balance Sheet" in c["text"] for c in tables)


def read(folder, name):
    return [json.loads(line) for line in (folder / name).read_text(encoding="utf-8").splitlines()]


def test_end_to_end_accounts_for_every_page_and_resumes(tmp_path):
    pdf = tmp_path / "small.pdf"
    build_pdf(pdf)
    report = ingest(pdf, tmp_path / "out", batch_size=2)

    pages = read(report.folder, "pages.jsonl")
    assert [(p["page"], p["status"]) for p in pages] == [(1, "ok"), (2, "ocr"), (3, "empty")]

    cells = read(report.folder, "cells.jsonl")
    revenue = [c for c in cells if c["row"] == "Revenue" and c["column"] == "2026"]
    assert [(c["value"], c["unit"], c["page"]) for c in revenue] == [("1,78,650", "crore", 1)]

    chunks = read(report.folder, "chunks.jsonl")
    assert any("dividend" in c["text"].lower() and c["source"] == "ocr" for c in chunks)
    assert len({c["chunk_id"] for c in chunks}) == len(chunks)

    batch = sorted((report.folder / "batches").glob("*.json"))[0]
    before = batch.stat().st_mtime_ns
    again = ingest(pdf, tmp_path / "out", batch_size=2)
    assert batch.stat().st_mtime_ns == before
    assert again.chunks == report.chunks
