"""Whose change is it, and in which year?

A sentence is only faulted when the source clearly gives the change to something else,
or to another year. Wherever the source does not make that clear, it is left alone.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import Decimal

from src.eval.metrics import numbers_in

_VALUE = r"(\d+(?:,\d+)*(?:\.\d+)?)"
_MOVED = re.compile(r"\b(?:(?:increas|decreas|grew|grow|rose|rise|rising|fell|fall|declin|reduc|drop|gain|"
                    r"jump|surg|chang)\w*|up|down|higher|lower|y-?o-?y)\b", re.IGNORECASE)
_PERCENT = re.compile(rf"{_VALUE}\)?\s*(?:%|per\s?cent)", re.IGNORECASE)
_AMOUNT = re.compile(rf"\b(?:by|of)\s+(?:approximately\s+|about\s+|around\s+)?(?:US)?[₹$]?\s*{_VALUE}",
                     re.IGNORECASE)

# Words that say what is measured, or nothing at all, rather than whose it is.
_COMMON = frozenset("""a all an and as at before after by for from in is it its of on or other others our per
    same the their this to total was we were which with overall net gross new number particulars note
    revenue revenues sales profit loss margin margins operating segment segments segmental growth grew change
    changes increase decrease expense expenses cost costs income spending expenditure military share percentage
    percent per cent year years yoy fiscal ended crore million billion usd inr amount value values current
    non basis consolidated standalone statement financial table figure north south east west central rest
    january february march april may june july august september october november december
    company group board gdp cc q1 q2 q3 q4""".split())
# Capitalised only because they open a sentence.
_OPENERS = frozenset("""however while whereas although despite these those there they that here when where
    since during between among compared following according additionally further moreover also both each
    such some many most more less one two three four five what how because if no not but world global""".split())
_USA = re.compile(r"\b(?:the\s+)?(?:United States(?: of America)?|U\.S\.A?\.?|USA?|America)\b(?!n)")
_UK = re.compile(r"\b(?:the\s+)?(?:United Kingdom|U\.K\.|UK|Britain)\b")

_LONG = r"(?:(?:January|February|March|April|May|June|July|August|September|October|November|December)" \
        r"\s+\d{1,2},?\s+)?(?:the\s+)?(?:fiscal\s+(?:year\s+)?|FY\s*)?"
_SPAN = re.compile(rf"\b(?:from|between)\s+{_LONG}(20\d\d)\s+(?:to|and)\s+{_LONG}(20\d\d)\b|"
                   r"\b(20\d\d)\s?[-–—]\s?((?:20)?\d\d)\b", re.IGNORECASE)
_SINCE = re.compile(rf"\b(?:(?:from|than|since|against|over|versus|vs\.?)\s+(?:(?:in|its|level|levels|that|of)\s+)*"
                    rf"|\bfrom\s+(?:the\s+)?(?:US)?[₹$]?\s*\d[^;]{{0,40}}?"  # from the 33 upheld in 2025
                    rf"|(?:compared|relative)\s+(?:to|with)\b[^.;%]{{0,60}}?){_LONG}(20\d\d)\b", re.IGNORECASE)
_OURS = re.compile(r"\b(?:we|our|us|company|company's|group|group's)\b", re.IGNORECASE)
_YEAR = re.compile(r"\b(20\d\d)\b")
_FACT = re.compile(r"(?:Table\.|\w+ statement,)\s+(.+?)(?:\s\([^)]*>[^)]*\)|\s\([A-Z][^)]*\))?\.\s+fiscal 20\d\d:")


@dataclass(frozen=True)
class Change:
    value: Decimal
    owners: frozenset[str]  # empty when the source does not make it clear
    years: frozenset[str]
    since: frozenset[str]
    row: bool = False  # named by a table's row or column, not by a name in running text


def _plain(text: str) -> str:
    return _UK.sub("Ukingdom", _USA.sub("Usa", text))


def _label_words(label: str) -> frozenset[str]:
    words = re.findall(r"[^\W\d_]{2,}", re.sub(r"\([^)]*\)", " ", _plain(label)).lower())
    return frozenset(words) - _COMMON


def _names(text: str) -> frozenset[str]:
    """Capitalised names in running text, one word each."""
    words = re.findall(r"\b[A-ZÀ-ÖØ-Þ][^\W\d_]+(?:-[A-Z][^\W\d_]+)*", _plain(text))
    return frozenset(part for w in words for part in w.lower().split("-")
                     if len(part) > 1) - _COMMON - _OPENERS


def _when(text: str) -> tuple[frozenset[str], frozenset[str]]:
    """The years a text is about, and the years it compares them with."""
    about, since = set(), set()

    def span(match: re.Match) -> str:
        start, end = (match[1], match[2]) if match[1] else (match[3], match[4])
        since.add(start)
        about.add(end if len(end) == 4 else start[:2] + end)
        return " "

    def baseline(match: re.Match) -> str:
        since.add(match[1])
        return " "

    text = _SINCE.sub(baseline, _SPAN.sub(span, text))
    return frozenset(about | set(_YEAR.findall(text))), frozenset(since)


def _clause(text: str, start: int, end: int) -> str:
    """The part of a sentence around a figure, cut where another statement begins."""
    left, right = 0, len(text)
    for mark in re.finditer(r";|\b(?:while|whereas|but)\b|\band\b", text):
        inside = text[left:start] if mark.end() <= start else text[end:right]
        if mark[0] == "and":
            other = text[left:mark.start()] if mark.end() <= start else text[mark.end():right]
            # "China and India rose": one statement. "China rose 7% and India 9%": two.
            if not (_PERCENT.search(other) and _names(other) and inside):
                continue
        if mark.end() <= start:
            left = mark.end()
        elif mark.start() >= end:
            right = mark.start()
            break
    return text[left:right]


def _found(pattern: re.Pattern, text: str) -> Iterable[tuple[Decimal, int, int]]:
    for match in pattern.finditer(text):
        yield Decimal(match[1].replace(",", "")), match.start(1), match.end()


def _spots(text: str) -> list[tuple[Decimal, int, int]]:
    """Figures a sentence gives near words for a change, and where they stand."""
    spots = {start: (value, start, end) for pattern in (_AMOUNT, _PERCENT)
             for value, start, end in _found(pattern, text)
             if _MOVED.search(f"{text[max(0, start - 90):start]} , {text[end:end + 40]}")}
    return [spots[start] for start in sorted(spots)]


def _described(text: str) -> list[tuple[Change, str]]:
    """Each change in a sentence, with the clause it stands in."""
    spots, described = _spots(text), []
    everywhere = _when(text)
    for n, (value, start, end) in enumerate(spots):
        clause = _clause(text, start, end)
        after = text[end:spots[n + 1][1] if n + 1 < len(spots) else len(text)]
        years, since = _when(after)
        if not since and len(spots) == 1:
            since = everywhere[1]
        owners = _names(clause)
        if not owners:
            owners, clause = _names(text), text
        described.append((Change(value, owners, years or everywhere[0], since), clause))
    return described


def _in_table(rows: list[list[str]]) -> Iterable[Change]:
    headings: list[str] = []
    for cells in rows:
        if not headings or any(_MOVED.search(c) or "growth" in c.lower() for c in cells[1:]
                               if not numbers_in(_YEAR.sub("", c)) or _SPAN.search(c)):
            headings = cells
            continue
        if len(cells) != len(headings):
            for cell in cells[1:]:
                yield from (Change(abs(n), frozenset(), frozenset(), frozenset()) for n in numbers_in(cell))
            continue
        row_is_change = bool(_MOVED.search(cells[0]))
        columns = sorted({y for h in headings for y in _YEAR.findall(h)})
        for heading, cell in zip(headings[1:], cells[1:]):
            if not (row_is_change or _MOVED.search(heading)):
                continue
            years, since = _when(heading)
            if not years:
                years, since = _when(cells[0])
            if not years and len(columns) == 2:
                years, since = frozenset(columns[1:]), frozenset(columns[:1])
            owners = _label_words(heading if row_is_change else cells[0])
            yield from (Change(abs(n), owners, years, since, row=True) for n in numbers_in(cell))


def changes_in(source: str) -> list[Change]:
    """Every change a source gives, with whose it is and when, as far as the source says."""
    fact = _FACT.match(source)
    if fact:
        years = sorted(set(re.findall(r"fiscal (20\d\d):", source)))
        stated = source.partition("Change:")[2]
        return [Change(n, _label_words(fact[1]), frozenset(years[-1:]), frozenset(years[:-1]), row=True)
                for n in numbers_in(stated)]
    found: list[Change] = []
    table: list[list[str]] = []
    for line in [*source.splitlines(), ""]:
        cells = line.split(" | ")
        if len(cells) > 2:
            table.append(cells)
            continue
        found += _in_table(table)
        table = []
        before: frozenset[str] = frozenset()
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z₹])", line):
            for change, clause in _described(sentence):
                # "The 24 per cent increase": of whatever the sentence before was about.
                # "Our revenue, helped by Topaz": the company's, whatever else is named.
                owners = frozenset() if _OURS.search(clause) else change.owners or before
                found.append(replace(change, owners=owners))
            before = _names(sentence)
    return found


def _rows_named(source: str) -> set[frozenset[str]]:
    """Row and column names, to recognise that a sentence is about one of them."""
    names = set()
    for line in source.splitlines():
        cells = line.split(" | ")
        if len(cells) > 2:
            names.add(_label_words(cells[0]))
            names |= {_label_words(c) for c in cells[1:] if not numbers_in(_YEAR.sub("", c))}
    return names


def _mentions(words: Iterable[str], text: str) -> bool:
    """Any of the words, allowing for "German" and "Germany"."""
    present = re.findall(r"[^\W\d_]{2,}", _plain(text).lower())
    return any(w == p or (min(len(w), len(p)) >= 4 and w[:4] == p[:4]) for w in words for p in present)


def _names_another(text: str, change: Change, rows: set[frozenset[str]], names: frozenset[str]) -> bool:
    """The text names something else the sources know: a name, or for a table another row or column."""
    if (_names(text) & names) - change.owners:
        return True
    present = set(re.findall(r"[^\W\d_]{2,}", _plain(text).lower()))
    return change.row and any(row and row <= present and not row & change.owners for row in rows)


def belongs(sentence: str, question: str, cited: list[str], evidence: list[str]) -> bool:
    """False if every place the cited sources give a change, it is someone else's or another year's."""
    claims = _described(sentence)
    if not claims:
        return True
    given = [change for source in cited for change in changes_in(source)]
    rows = {name for source in evidence for name in _rows_named(source)}
    names = frozenset().union(*(_names(line) for source in evidence for line in source.splitlines()))
    asked_years = frozenset(_YEAR.findall(question))

    def fits(claim: Change, clause: str, change: Change) -> bool:
        if change.owners:
            for text in (clause, sentence, question):
                if _mentions(change.owners, text):
                    break
                if _names_another(text, change, rows, names):
                    return False
        said = claim.years or (frozenset() if claim.since else asked_years)
        if change.years and said and not change.years & (said | claim.since):
            return False
        return not (change.since and claim.since and not change.since & claim.since)

    for claim, clause in claims:
        places = [c for c in given if c.value == claim.value]
        if places and not any(fits(claim, clause, place) for place in places):
            return False
    return True
