"""Every golden-set label must be traceable to the page it names."""

import json
import re
from collections import Counter
from decimal import Decimal

import pymupdf
import pytest

from src.config import PROJECT_ROOT
from src.eval.metrics import numbers_in

GOLDEN = PROJECT_ROOT / "evaluation" / "golden_set.jsonl"
REPORT = PROJECT_ROOT / "data" / "sample_documents" / "infosys_annual_report.pdf"
CATEGORIES = {"text", "table_cell", "comparison", "multi_page", "unanswerable"}


def squash(text: str) -> str:
    return " ".join(text.split())


def load() -> list[dict]:
    return [json.loads(line) for line in GOLDEN.read_text(encoding="utf-8").splitlines() if line]


@pytest.fixture(scope="module")
def pages() -> list[str]:
    if not REPORT.exists():
        pytest.skip("Infosys report is not in data/sample_documents")
    with pymupdf.open(REPORT) as document:
        return [squash(page.get_text()) for page in document]


def test_set_is_large_and_mixed():
    items = load()
    counts = Counter(item["category"] for item in items)
    assert len(items) >= 60
    assert set(counts) == CATEGORIES
    assert counts["unanswerable"] >= 10
    assert len({item["id"] for item in items}) == len(items)
    assert len({item["question"] for item in items}) == len(items)


def test_answerability_matches_evidence():
    for item in load():
        answerable = item["category"] != "unanswerable"
        assert item["answerable"] is answerable, item["id"]
        assert bool(item["evidence"]) is answerable, item["id"]
        if answerable:
            assert item["answer"].strip(), item["id"]


def test_quotes_are_on_the_named_pages(pages):
    for item in load():
        for evidence in item["evidence"]:
            page = pages[evidence["page"] - 1]
            assert squash(evidence["quote"]) in page, f'{item["id"]}: {evidence["quote"]!r}'
            printed = re.search(r"Infosys Integrated Annual Report 2025-26 (\d+)", page)
            if printed and evidence["printed_page"] is not None:
                assert int(printed[1]) == evidence["printed_page"], item["id"]


def test_values_are_quoted_or_derived_from_quoted_figures(pages):
    for item in load():
        quoted = numbers_in(" ".join(e["quote"] for e in item["evidence"]))
        for value in item.get("values", []):
            expected = Decimal(value["value"].replace(",", ""))
            if "derivation" not in value:
                assert expected in quoted, f'{item["id"]}: {value["value"]}'
                continue
            left, operator, right = value["derivation"].split()
            a, b = (Decimal(n.replace(",", "")) for n in (left, right))
            assert {a, b} <= quoted, item["id"]
            result = {"-": a - b, "+": a + b, "%": (a - b) / b * 100}[operator]
            assert abs(result - expected) <= Decimal("0.05"), f'{item["id"]}: {result}'


@pytest.mark.parametrize("name", ["holdout_set.jsonl", "holdout2_set.jsonl"])
def test_held_back_quotes_are_on_the_named_pages(pages, name):
    """The held-back questions are scored only; never tune search against them."""
    path = GOLDEN.with_name(name)
    held = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert not {item["question"] for item in held} & {item["question"] for item in load()}
    for item in held:
        for evidence in item["evidence"]:
            assert squash(evidence["quote"]) in pages[evidence["page"] - 1], item["id"]
