"""Check each sentence of a draft answer against the evidence it cites.

This catches invented citations and figures. It cannot tell whether a figure
that is in the source has been given the right meaning.
"""

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from src.agent.ownership import belongs
from src.eval.metrics import numbers_in

_CITATION = re.compile(r"\[\s*([EF]\d+(?:\s*,\s*[EF]\d+)*)\s*\]")
# A sentence ends at punctuation, plus any citations that trail it.
_BOUNDARY = re.compile(r"(?<=[.!?])(?<!U\.[SK]\.)(?:\s*\[[^\]]*\])*\s+(?=[A-Z₹\"'(-])|\n+")

# "According to source E1": the label is not a figure, and means nothing to the reader.
_SOURCE_NAMED = re.compile(r",?\s*\b(?:according to|as (?:stated|shown|listed|given|reported) in|in|from|per)\s+"
                           r"(?:the\s+)?sources?\s+[EF]\d+\b(?!\s*(?:,|and|or)\s*[EF]\d),?", re.IGNORECASE)

# "This figure", "it": about the sentence before, unlike "this report" or "this year".
_POINTS_BACK = re.compile(
    r"(?:(?:however|conversely|additionally|moreover|furthermore|meanwhile|also),?\s+)?"
    r"(?:it|its|they|their|this|that|these|those|such|the (?:former|latter|same))\b"
    r"(?!\s+(?:annual\s+)?(?:report|document|year|index|company|group)\b)", re.IGNORECASE)

_MONTHS = ("January|February|March|April|May|June|July|August|September|October|November|"
           "December")
_PERIOD = re.compile(rf"\b(?:(?:{_MONTHS})\s+\d{{1,2}}\b,?\s*)?(?:(?:fiscal(?:\s+year)?|FY)\s*)?"
                     rf"\b(20\d\d)\b|\b(?:{_MONTHS})\s+\d{{1,2}}\b", re.IGNORECASE)
_NUM = r"(?:US)?[₹$]?\s*(\d+(?:,\d+)*(?:\.\d+)?)"
_UP = re.compile(r"\b(?:increas|rose|rise|grew|grow|higher)\w*", re.IGNORECASE)
_DOWN = re.compile(r"\b(?:decreas|fell|fall|declin|lower|reduc|drop)\w*", re.IGNORECASE)
_FROM_TO = re.compile(rf"\bfrom\s+{_NUM}.{{0,90}}?\bto\s+{_NUM}")
_BY = re.compile(rf"(?:{_UP.pattern}|{_DOWN.pattern})(?:\s+\w+){{0,2}}?\s+by\s+"
                 rf"(?:approximately\s+|about\s+|around\s+)?{_NUM}(?![\d,.]*\s*(?:%|per\s?cent\b))", re.IGNORECASE)
# "an increase of 444", "a decline in revenue of 20"; not "higher revenue of 9,000", an amount.
_CHANGE_OF = (r"\b(?:increase|decrease|rise|growth|gain|decline|reduction|fall|drop)"
              r"(?:\s+in(?:\s+[\w'’-]+){1,5}?)?\s+of\s+")
_CHANGE_SIZE = re.compile(rf"{_CHANGE_OF}(?:approximately\s+|about\s+|around\s+)?{_NUM}"
                          r"(?![\d,.]*\s*(?:%|per\s?cent\b))", re.IGNORECASE)
# Percentages. _MOVED is what a change is called; "rose to 5%" gives a level, not a change.
_MOVED = (r"\b(?:(?:increas|decreas|grew|grow|rose|rise|rising|fell|fall|declin|reduc|drop|gain|"
          r"jump|surg)\w*|up|down|higher|lower)\b")
_PERCENT = r"\(?[-−+]?\s*(\d+(?:\.\d+)?)\)?\s*(?:%|per\s?cent\b)"
_CLAIMED_PERCENT = [re.compile(pattern, re.IGNORECASE) for pattern in (
    rf"{_MOVED}(?:\s+(?!to\b|from\b|at\b)[\w'’-]+){{0,6}}?\s+{_PERCENT}",  # grew by 9.6%
    rf"{_PERCENT}\s+(?:[\w-]+\s+){{0,2}}?{_MOVED}",  # a 9.6% increase
    rf"{_MOVED}[^;()]{{0,60}}\({_PERCENT}\s*\)",  # increased by 15,660 crore (9.61%)
)]
_CHANGE_HEADING = re.compile(rf"{_MOVED}|\bchanges?\b|\bgrowth\b|\by-?o-?y\b|"
                             r"\b(?:less|more|fewer) than\b", re.IGNORECASE)


@dataclass(frozen=True)
class Evidence:
    label: str
    page: int
    printed_page: int | None
    text: str
    document_id: str = ""
    figures: tuple[tuple[str, str], ...] = ()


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
    return numbers_in(_without_periods(_SOURCE_NAMED.sub(" ", sentence)))


def _percent_changes(source: Evidence) -> set[Decimal]:
    """The percentages a source gives as changes, in prose or under a heading such as "% change"."""
    found: set[Decimal] = set()
    headings: list[str] = []
    for line in source.text.splitlines():
        cells = line.split(" | ")
        if len(cells) > 2:
            if not headings or any(_CHANGE_HEADING.search(cell) and not numbers_in(
                    _without_periods(cell)) for cell in cells[1:]):
                headings = cells
                continue
            for i, cell in enumerate(cells[1:], 1):
                # A row that does not line up with the headings gets the benefit of the doubt.
                if (len(cells) != len(headings) or _CHANGE_HEADING.search(headings[i])
                        or _CHANGE_HEADING.search(cells[0])):
                    found |= {abs(number) for number in numbers_in(cell)}
        for part in re.split(r"(?<=[^\d\s])[.;]\s+|;\s+", line):
            for match in re.finditer(_PERCENT, part, re.IGNORECASE):
                before, after = part[max(0, match.start() - 90):match.start()], part[match.end():]
                level = re.search(r"\b(?:to|from|at)\s*$", before)
                if not level and _CHANGE_HEADING.search(f"{before} , {after[:40]}"):
                    found.add(Decimal(match[1]))
    return found


def _change_is_consistent(sentence: str, labels: tuple[str, ...],
                          sources: dict[str, Evidence]) -> bool:
    """A change must point the right way, and its size must be given, not worked out.

    The source has to call it the change: one part of an increase is not the increase.
    """
    text = _without_periods(sentence)
    up, down = bool(_UP.search(text)), bool(_DOWN.search(text))
    for old, new in _FROM_TO.findall(text):
        old, new = (Decimal(n.replace(",", "")) for n in (old, new))
        if (up and not down and new < old) or (down and not up and new > old):
            return False
    for size in _BY.findall(text) + _CHANGE_SIZE.findall(text):
        stated = re.compile(rf"(?:\bby\s+|{_CHANGE_OF})(?:US)?[₹$]?\s*{re.escape(size)}(?![\d,])",
                            re.IGNORECASE)
        if not any(label.startswith("F") and size in sources[label].text
                   or stated.search(sources[label].text) for label in labels):
            return False
    claimed = {Decimal(n) for pattern in _CLAIMED_PERCENT for n in pattern.findall(text)}
    if claimed:
        given = set().union(*(_percent_changes(sources[label]) for label in labels))
        return all(_supported(n, given) for n in claimed)
    return True


_SUB_PERIOD = re.compile(rf"\b({_MONTHS})\s+20\d\d\b|\b(first|second|third|fourth)\s+quarter\b|"
                         r"\b(Q[1-4])\b", re.IGNORECASE)


_YEAR_END = re.compile(rf"(?:year ended|as at)\s+({_MONTHS})\s+3[01]\b", re.IGNORECASE)


def _covers_period(question: str, sources: list[Evidence], evidence: list[Evidence]) -> bool:
    """A full-year figure does not answer a question about one month or quarter."""
    year_ends = {month.lower() for item in evidence for month in _YEAR_END.findall(item.text)}
    wanted = [period for match in _SUB_PERIOD.findall(question)
              if (period := next(filter(None, match))).lower() not in year_ends]
    return all(any(period.lower() in source.text.lower() for source in sources)
               for period in wanted)


# How statement pages and their figures are headed when they are given to the model.
_BASIS = re.compile(r"(standalone|consolidated) (?:\||statement)", re.IGNORECASE)


def _figures_on(basis: str, source: Evidence) -> set[Decimal] | None:
    """The figures in a source that can be the given kind, or None if it is all the other."""
    whole = _BASIS.match(source.text)
    if whole:
        return numbers_in(source.text) if whole[1].lower() == basis else None
    other = "consolidated" if basis == "standalone" else "standalone"
    kept, excluded = [], set()
    for line in source.text.splitlines():
        cells = line.lower().split(" | ")
        if len(cells) > 2 and "standalone" in line.lower() and "consolidated" in line.lower():
            # Headings of a table showing both: leave out the other kind's columns.
            excluded = {i for i, cell in enumerate(cells) if other in cell and basis not in cell}
            width = len(cells)
        elif excluded and len(cells) == width:
            line = " | ".join(cell for i, cell in enumerate(cells) if i not in excluded)
        kept.append(line)
    return numbers_in("\n".join(kept))


def _basis_agrees(sentence: str, labels: tuple[str, ...], sources: dict[str, Evidence],
                  asked: set[Decimal]) -> bool:
    """A "standalone" figure must not come from the consolidated accounts, or the reverse.

    Sentences naming both kinds, and text that does not say which it means, are left alone.
    """
    named = {word for word in ("standalone", "consolidated") if word in sentence.lower()}
    if len(named) != 1:
        return True
    basis = named.pop()
    fitting = [found for label in labels
               if (found := _figures_on(basis, sources[label])) is not None]
    figures = asked.union(*fitting)
    return bool(fitting) and all(_supported(n, figures) for n in claimed_figures(sentence))


def _lettered_row_agrees(sentence: str, cited: list[Evidence]) -> bool:
    """In a table with rows called A, B and C, B's figure must come from B's row."""
    text = _CITATION.sub(" ", sentence)
    named = set(re.findall(r"(?<=\w[ ,])\s?([A-HJ-Z])\b(?![.'’&/-]\w)", text))
    named_as_row: set[str] = set()
    rows: dict[str, set[Decimal]] = {}
    elsewhere: set[Decimal] = set()
    before = ""  # the first cell of the line above, which is what the rows are: "Student"
    for line in (line for source in cited for line in source.text.splitlines()):
        cells = [cell.strip() for cell in line.split(" | ")]
        if len(cells) > 2 and re.fullmatch("[A-Z]", cells[0]):
            if len(before) > 1:  # "Student D", though the table may have no D
                named_as_row |= set(re.findall(rf"\b(?i:{re.escape(before)})\s+([A-Z])\b", text))
            rows.setdefault(cells[0], set()).update(numbers_in(" | ".join(cells[1:])))
        else:
            elsewhere |= numbers_in(line)
        before = cells[0]
    named = named & set(rows) or named_as_row
    if len(rows) < 2 or not named:
        return True
    own = elsewhere.union(*(rows.get(name, set()) for name in named))
    others = set().union(*rows.values()) - own
    return not claimed_figures(sentence) & others


_WORD = re.compile(r"[^\W\d_]{3,}")
_PLAIN = set("the and that this with for from has had have was were are its their which into been "
             "being also than but not report states stated says according".split())


def _words(text: str) -> set[str]:
    """What a text is about: its words cut short, so that "closed" and "closes" are the same."""
    return {word[:5] for word in _WORD.findall(_CITATION.sub(" ", text).lower())
            if word not in _PLAIN}


def _closer_source(sentence: str, label: str, evidence: list[Evidence]) -> Evidence | None:
    """Another passage of the same PDF that says far more of a sentence than the one it names."""
    said, cited = _words(sentence), next(item for item in evidence if item.label == label)
    # Figures have already been found on the page named, which says more than words do.
    if len(said) < 5 or not label.startswith("E") or claimed_figures(sentence):
        return None

    def share(item: Evidence) -> float:
        return len(said & _words(item.text)) / len(said)

    others = [item for item in evidence if item.label.startswith("E") and item.page != cited.page
              and item.document_id == cited.document_id]
    best = max(others, key=share, default=None)
    if best and share(best) >= 0.75 and share(best) - share(cited) >= 0.25:
        return best
    return None


def check_sentences(draft: str, question: str, evidence: list[Evidence]) -> list[Sentence]:
    """Keep sentences whose citations all exist and whose figures all appear in them.

    A sentence that names the wrong page is given the right one, if it passes the same checks.
    """
    accepted = []
    for sentence in _checked(draft, question, evidence):
        if len(set(sentence.labels)) == 1:
            label = sentence.labels[0]
            if closer := _closer_source(sentence.text, label, evidence):
                moved = _CITATION.sub(f"[{closer.label}]", sentence.text)
                sentence = next(iter(_checked(moved, question, evidence)), sentence)
        accepted.append(sentence)
    return accepted


def _checked(draft: str, question: str, evidence: list[Evidence]) -> list[Sentence]:
    sources = {item.label: item for item in evidence}
    asked = numbers_in(question)
    everywhere = asked.union(*(numbers_in(item.text) for item in evidence))
    accepted = []
    removed = False  # was the sentence before this one?
    for sentence in split_sentences(draft):
        if _SOURCE_NAMED.search(sentence):
            sentence = _SOURCE_NAMED.sub(
                lambda m: "," if m.start() and m[0][0] != "," and m[0][-1] == "," else "", sentence).strip()
            sentence = sentence[:1].upper() + sentence[1:]
        orphan, removed = removed and bool(_POINTS_BACK.match(sentence)), True
        if orphan:
            continue
        labels = tuple(label.strip() for group in _CITATION.findall(sentence)
                       for label in group.split(","))
        if not labels or any(label not in sources for label in labels):
            continue
        available = asked.union(*(numbers_in(sources[label].text) for label in labels))
        # A figure calculated from a cited page counts, and its source is added to the citations.
        missing = claimed_figures(sentence) - available
        pages = {sources[label].page for label in labels}
        for item in evidence:
            if missing and item.label.startswith("F") and item.page in pages:
                found = missing & numbers_in(item.text)
                if found:
                    labels, missing = (*labels, item.label), missing - found
                    available |= numbers_in(item.text)
        years = {Decimal(y) for y in _PERIOD.findall(_CITATION.sub(" ", sentence)) if y}
        if (years <= everywhere
                and _covers_period(question, [sources[x] for x in labels if x in sources], evidence)
                and all(_supported(n, available) for n in claimed_figures(sentence))
                and _change_is_consistent(sentence, labels, sources)
                and belongs(_CITATION.sub(" ", sentence), question,
                            [sources[label].text for label in labels], [e.text for e in evidence])
                and _lettered_row_agrees(sentence, [sources[label] for label in labels])
                and _basis_agrees(sentence, labels, sources, asked)):
            accepted.append(Sentence(sentence, labels))
            removed = False
    return accepted
