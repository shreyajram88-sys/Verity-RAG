"""Check each sentence of a draft answer against the evidence it cites.

This catches invented citations and figures. It cannot tell whether a figure
that is in the source has been given the right meaning.
"""

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from src.eval.metrics import numbers_in

_CITATION = re.compile(r"\[\s*([EF]\d+(?:\s*,\s*[EF]\d+)*)\s*\]")
# A sentence ends at punctuation, plus any citations that trail it.
_BOUNDARY = re.compile(r"(?<=[.!?])(?:\s*\[[^\]]*\])*\s+(?=[A-Z₹\"'(-])|\n+")


_MONTHS = ("January|February|March|April|May|June|July|August|September|October|November|"
           "December")
_PERIOD = re.compile(rf"\b(?:(?:{_MONTHS})\s+\d{{1,2}}\b,?\s*)?(?:(?:fiscal(?:\s+year)?|FY)\s*)?"
                     rf"\b(20\d\d)\b|\b(?:{_MONTHS})\s+\d{{1,2}}\b", re.IGNORECASE)
_NUM = r"₹?\s*(\d+(?:,\d+)*(?:\.\d+)?)"
_UP = re.compile(r"\b(?:increas|rose|rise|grew|grow|higher)\w*", re.IGNORECASE)
_DOWN = re.compile(r"\b(?:decreas|fell|fall|declin|lower|reduc|drop)\w*", re.IGNORECASE)
_FROM_TO = re.compile(rf"\bfrom\s+{_NUM}.{{0,90}}?\bto\s+{_NUM}")
_BY = re.compile(rf"(?:{_UP.pattern}|{_DOWN.pattern})(?:\s+\w+){{0,2}}?\s+by\s+"
                 rf"(?:approximately\s+|about\s+|around\s+)?{_NUM}(?![\d,.]*\s*%)", re.IGNORECASE)


@dataclass(frozen=True)
class Evidence:
    label: str
    page: int
    printed_page: int | None
    text: str


@dataclass(frozen=True)
class Sentence:
    text: str
    labels: tuple[str, ...]


def split_sentences(text: str) -> list[str]:
    pieces, start = [], 0
    for match in _BOUNDARY.finditer(text):
        pieces.append(text[start:match.end()])
        start = match.end()
    pieces.append(text[start:])
    return [p.strip() for p in pieces if p.strip()]


def _supported(number: Decimal, available: set[Decimal]) -> bool:
    """Present as written, or as a rounding of a figure with more decimal places."""
    exponent = number.as_tuple().exponent
    if number in available:
        return True
    return exponent < 0 and any(
        value.quantize(number, rounding=ROUND_HALF_UP) == number for value in available
        if value.as_tuple().exponent < exponent)


def _without_periods(text: str) -> str:
    return _PERIOD.sub(" ", _CITATION.sub(" ", text))


def claimed_figures(sentence: str) -> set[Decimal]:
    """The figures a sentence asserts, not the years and dates it is about."""
    return numbers_in(_without_periods(sentence))


def _change_is_consistent(sentence: str, labels: tuple[str, ...],
                          sources: dict[str, Evidence]) -> bool:
    """A change must point the right way, and its size must be given, not worked out."""
    text = _without_periods(sentence)
    up, down = bool(_UP.search(text)), bool(_DOWN.search(text))
    for old, new in _FROM_TO.findall(text):
        old, new = (Decimal(n.replace(",", "")) for n in (old, new))
        if (up and not down and new < old) or (down and not up and new > old):
            return False
    for size in _BY.findall(text):
        stated = re.compile(rf"(?:\bby|increase of|decrease of)\s+₹?\s*{re.escape(size)}(?![\d,])")
        if not any(label.startswith("F") and size in sources[label].text
                   or stated.search(sources[label].text) for label in labels):
            return False
    return True


def check_sentences(draft: str, question: str, evidence: list[Evidence]) -> list[Sentence]:
    """Keep sentences whose citations all exist and whose figures all appear in them."""
    sources = {item.label: item for item in evidence}
    asked = numbers_in(question)
    everywhere = asked.union(*(numbers_in(item.text) for item in evidence))
    accepted = []
    for sentence in split_sentences(draft):
        labels = tuple(label.strip() for group in _CITATION.findall(sentence)
                       for label in group.split(","))
        if not labels or any(label not in sources for label in labels):
            continue
        available = asked.union(*(numbers_in(sources[label].text) for label in labels))
        years = {Decimal(y) for y in _PERIOD.findall(_CITATION.sub(" ", sentence)) if y}
        if (years <= everywhere
                and all(_supported(n, available) for n in claimed_figures(sentence))
                and _change_is_consistent(sentence, labels, sources)):
            accepted.append(Sentence(sentence, labels))
    return accepted
