"""Reading PDFs when Windows blocks the usual reader's file."""

import builtins
import json
import sys

import pymupdf
import pytest

from src.ingestion import pipeline
from src.ingestion.pipeline import ingest
from src.ingestion.text import respaced, tidy


@pytest.fixture
def blocked(monkeypatch):
    """What Windows does: the import fails, though the file is there."""
    real = builtins.__import__

    def refuse(name, *args, **kwargs):
        if name.startswith("docling_parse"):
            raise ImportError("An Application Control policy has blocked this file.")
        return real(name, *args, **kwargs)

    for name in [n for n in sys.modules if n.startswith("docling_parse")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(builtins, "__import__", refuse)


@pytest.fixture
def report(tmp_path):
    """A ruled table with a printed (long) minus sign, which the backup keeps."""
    page = (pdf := pymupdf.open()).new_page()
    page.insert_text((60, 60), "Spending by country (%)", fontsize=14)
    font = pymupdf.Font("helv")
    for r, row in enumerate([("Country", "2024\u201325", "2016\u201325"),
                             ("United States", "\u20137.5", "11.0"),
                             ("China", "7.4", "62.0"), ("Italy", "\u20132.5", "\u201333.1")]):
        for c, value in enumerate(row):
            cell = pymupdf.Rect(60 + c * 150, 80 + r * 24, 210 + c * 150, 104 + r * 24)
            page.draw_rect(cell)
            writer = pymupdf.TextWriter(page.rect)
            writer.append((cell.x0 + 6, cell.y1 - 8), value, font=font, fontsize=11)
            writer.write_text(page)
    pdf.save(tmp_path / "report.pdf")
    return tmp_path / "report.pdf"


def rows(folder, name):
    return [json.loads(line) for line in (folder / name).read_text(encoding="utf-8").splitlines()]


def test_a_blocked_reader_is_replaced_and_decreases_are_kept(blocked, report, tmp_path):
    assert pipeline.reader_blocked()
    found = ingest(report, tmp_path / "out")
    assert found.failed_pages == []
    numbers = {(c["row"], c["column"]): c["number"] for c in rows(found.folder, "cells.jsonl")}
    assert numbers[("United States", "2024-25")] == "-7.5"
    assert numbers[("Italy", "2016-25")] == "-33.1" and numbers[("China", "2024-25")] == "7.4"
    assert "backup_reader" in rows(found.folder, "pages.jsonl")[0]["warnings"]


def test_the_usual_reader_is_used_when_it_loads(monkeypatch):
    monkeypatch.setitem(sys.modules, "docling_parse.pdf_parsers", object())
    monkeypatch.setitem(sys.modules, "docling_parse", object())
    assert not pipeline.reader_blocked()


@pytest.mark.parametrize("printed, tidied", [
    ("\u20137.5 ", "-7.5"), ("\u2212 2.0", "-2.0"), ("- 4.9%", "-4.9%"), ("\u2013", "-"),
    ("As at March 31 , 2026", "As at March 31, 2026"), ("1,78,650", "1,78,650"),
    ("(1,244)", "(1,244)"), ("2016\u201325", "2016-25"), ("fiscal 2025 \u2013 26", "fiscal 2025 - 26"),
    ("Profit \u2013 net", "Profit - net"),
])
def test_tidying(printed, tidied):
    assert tidy(printed).strip() == tidied


@pytest.mark.parametrize("turned", [0, 90])
def test_numbers_printed_close_together_stay_apart(tmp_path, turned):
    """By itself this reader joins them, and "92% 17% 25%" is not a number."""
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.document import InputDocument

    from src.ingestion.backup_reader import BackupReader

    page = (pdf := pymupdf.open()).new_page()
    for n, value in enumerate(("92%", "17%", "25%")):
        page.insert_text((60 + n * 22, 90), value, fontsize=9)
    page.set_rotation(turned)
    pdf.save(tmp_path / "close.pdf")
    reader = InputDocument(path_or_stream=tmp_path / "close.pdf", format=InputFormat.PDF,
                           backend=BackupReader)._backend
    found = reader.load_page(0).get_segmented_page()
    reader.unload()
    assert "92% 17% 25%" in " ".join(" ".join(line.text for line in found.textline_cells).split())
    if turned:  # the two libraries place words differently here, so whole lines are used
        assert found.word_cells == []
        return
    assert [word.text for word in found.word_cells] == ["92%", "17%", "25%"]
    line = found.textline_cells[0].rect.to_bounding_box()
    for word in found.word_cells:  # on the same line of the page
        box = word.rect.to_bounding_box()
        assert box.t - 3 < (line.t + line.b) / 2 < box.b + 3 and line.l - 2 < box.l < line.r


PRINTED = ("Using w = 1/d, their weights are 1.00, 0.50, and\n0.25 respectively. The total weighted vote for "
           "Class A is 1.50, while Class B receives 0.25. Standard k-NN vs Weighted k-NN")


@pytest.mark.parametrize("read, wanted", [
    ("their weights are 1 . 00, 0 . 50, and 0 . 25 respectively .",
     "their weights are 1.00, 0.50, and 0.25 respectively."),
    ("vote for Class A is 1 . 50, w hile Class B receives 0 . 25 .",
     "vote for Class A is 1.50, while Class B receives 0.25."),
    ("Standard k - NN vs Weighted k-NN", "Standard k-NN vs Weighted k-NN"),
    ("Something this page does not say at all . 5", "Something this page does not say at all . 5"),
    # One character read differently must not spoil the rest.
    ("• Using w = 1/d, their weights are 1 . 00, 0 . 50, and 0 . 25 respectively . The total weighted vote for "
     "Class A is 1 . 50, w hile", None),
])
def test_spaces_are_taken_from_the_page_itself(read, wanted):
    fixed = respaced(read, PRINTED)
    if wanted is None:
        assert "1.50" in fixed and "0.50" in fixed and fixed.startswith("•")
        assert "".join(fixed.split()) == "".join(read.split())
    else:
        assert fixed == wanted
