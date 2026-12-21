"""Deterministic retrieval, citation and abstention metrics. No model judges these.

Retrieval is scored on page numbers, so labels survive changes to chunking.
"""

import math
import re
from collections.abc import Collection, Iterable, Sequence
from decimal import Decimal

_NUMBER = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")


def _unique(pages: Sequence[int]) -> list[int]:
    """Keep the first occurrence of each page, preserving rank order."""
    return list(dict.fromkeys(pages))


def _require(relevant: Collection[int]) -> None:
    if not relevant:
        raise ValueError("Retrieval metrics need at least one relevant page")


def recall_at_k(ranked: Sequence[int], relevant: Collection[int], k: int) -> float:
    _require(relevant)
    return len(set(_unique(ranked)[:k]) & set(relevant)) / len(set(relevant))


def grouped_recall_at_k(ranked: Sequence[int], groups: Sequence[Collection[int]], k: int) -> float:
    """Share of facts found, where each fact may be stated on any page of its group."""
    _require(groups)
    top = set(_unique(ranked)[:k])
    return sum(bool(top & set(group)) for group in groups) / len(groups)


def reciprocal_rank(ranked: Sequence[int], relevant: Collection[int]) -> float:
    for rank, page in enumerate(_unique(ranked), 1):
        if page in relevant:
            return 1 / rank
    return 0.0


def ndcg_at_k(ranked: Sequence[int], relevant: Collection[int], k: int) -> float:
    _require(relevant)
    gain = sum(1 / math.log2(rank + 1)
               for rank, page in enumerate(_unique(ranked)[:k], 1) if page in relevant)
    ideal = sum(1 / math.log2(rank + 1)
                for rank in range(1, min(len(set(relevant)), k) + 1))
    return gain / ideal


def numbers_in(text: str) -> set[Decimal]:
    """Numbers in `text`, ignoring Indian or Western digit grouping."""
    return {Decimal(match.replace(",", "")) for match in _NUMBER.findall(text)}


def cell_matches(answer: str, value: str, unit: str | None) -> bool:
    """True when the answer states the expected figure with the expected unit."""
    if not numbers_in(value) <= numbers_in(answer):
        return False
    return unit is None or unit.lower() in answer.lower()


def citation_page_scores(cited: Iterable[int], relevant: Collection[int]) -> tuple[float, float]:
    """Precision and recall of the cited pages."""
    _require(relevant)
    cited = set(cited)
    found = cited & set(relevant)
    precision = len(found) / len(cited) if cited else 0.0
    return precision, len(found) / len(set(relevant))


def abstention_scores(
    outcomes: Iterable[tuple[bool, bool]],
) -> tuple[float | None, float | None]:
    """Precision and recall of abstaining, from (answerable, abstained) pairs."""
    outcomes = list(outcomes)
    correct = sum(1 for answerable, abstained in outcomes if abstained and not answerable)
    abstained = sum(1 for _, abstained in outcomes if abstained)
    unanswerable = sum(1 for answerable, _ in outcomes if not answerable)
    return (correct / abstained if abstained else None,
            correct / unanswerable if unanswerable else None)
