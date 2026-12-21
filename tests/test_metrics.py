"""Metrics checked against values worked out by hand."""

import math

import pytest

from src.eval.metrics import (
    abstention_scores,
    cell_matches,
    citation_page_scores,
    grouped_recall_at_k,
    ndcg_at_k,
    recall_at_k,
    reciprocal_rank,
)

# Ranked page numbers returned by a retriever; pages 12 and 40 are the answers.
RANKED = [7, 12, 3, 40, 9]
RELEVANT = {12, 40}


@pytest.mark.parametrize("k, expected", [(1, 0.0), (2, 0.5), (4, 1.0)])
def test_recall_at_k(k, expected):
    assert recall_at_k(RANKED, RELEVANT, k) == expected


def test_grouped_recall_accepts_any_page_that_states_the_fact():
    groups = [{287, 77}, {355}]
    assert grouped_recall_at_k([77, 12, 355], groups, 1) == 0.5
    assert grouped_recall_at_k([77, 12, 355], groups, 3) == 1.0
    assert grouped_recall_at_k([12], groups, 3) == 0.0


def test_reciprocal_rank_uses_first_relevant_result():
    assert reciprocal_rank(RANKED, RELEVANT) == 0.5
    assert reciprocal_rank([1, 2], RELEVANT) == 0.0


def test_ndcg_at_k():
    gain = 1 / math.log2(3) + 1 / math.log2(5)  # hits at ranks 2 and 4
    ideal = 1 + 1 / math.log2(3)
    assert ndcg_at_k(RANKED, RELEVANT, 5) == pytest.approx(gain / ideal)


def test_repeated_pages_are_counted_once():
    """Several chunks from one page must not inflate the score."""
    assert ndcg_at_k([12, 12, 40], RELEVANT, 3) == 1.0
    assert reciprocal_rank([7, 7, 12], RELEVANT) == 0.5


@pytest.mark.parametrize("metric", [recall_at_k, ndcg_at_k])
def test_retrieval_metrics_need_relevant_pages(metric):
    with pytest.raises(ValueError):
        metric(RANKED, set(), 5)


@pytest.mark.parametrize("answer", [
    "Revenue was ₹1,62,990 crore.", "Revenue was 162990 crore.", "₹ 162,990 crore",
])
def test_cell_matches_across_digit_grouping(answer):
    assert cell_matches(answer, "1,62,990", "crore")


@pytest.mark.parametrize("answer", [
    "Revenue was 1,62,991 crore.",   # wrong figure
    "Revenue was 1,62,990 million.",  # wrong unit
    "Revenue was 11,62,990 crore.",   # contains the digits but is another number
])
def test_cell_rejects_wrong_figure_or_unit(answer):
    assert not cell_matches(answer, "1,62,990", "crore")


def test_cell_keeps_decimals_and_percentages():
    assert cell_matches("Margin was 21.1%.", "21.1", "%")
    assert not cell_matches("Margin was 211%.", "21.1", "%")


def test_citation_page_scores():
    assert citation_page_scores(cited=[12, 13], relevant=RELEVANT) == (0.5, 0.5)
    assert citation_page_scores(cited=[], relevant=RELEVANT) == (0.0, 0.0)


def test_abstention_scores():
    # (question is answerable, system abstained)
    outcomes = [(False, True), (False, False), (True, True), (True, False)]
    assert abstention_scores(outcomes) == (0.5, 0.5)


def test_abstention_is_undefined_without_cases():
    assert abstention_scores([(True, False)]) == (None, None)
