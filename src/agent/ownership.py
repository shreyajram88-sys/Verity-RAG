"""Whose figure is it, for which year, what does it measure, and did it go up or down?

A sentence is only faulted when the source clearly gives the figure to something else,
to another year, as a share and not an amount, or as a change the other way. Wherever the source does not make that
clear, the sentence is left alone.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal

from src.agent.measures import differ, measures, misnamed
from src.eval.metrics import numbers_in

_MONTH = ("(?:January|February|March|April|May|June|July|August|September|October|November|December)")
_VALUE = r"(\d+(?:,\d+)*(?:\.\d+)?)"
_FIGURE = re.compile(rf"(?<![\w.]){_VALUE}(?![\w]|[.,]\d)")
# Numbers that are part of a name: "Note 2.9", "Scope 2", "CO 2".
_NUMBERED = re.compile(r"\b(?:notes?|pages?|figures?|fig\.|tables?|scope|section|chapter|tier|top|phase|co|ch|n|sf|nf)"
                       r"\s*$", re.IGNORECASE)
_UP = r"(?:increas|grew|grow|rose|rise|rising|gain|jump|surg)\w*|up|higher|more"
_DOWN = r"(?:decreas|fell|fall|declin|reduc|drop)\w*|down|lower|less|fewer"
_WAY = re.compile(rf"\b(?:({_UP})|({_DOWN}))\b", re.IGNORECASE)
_MOVED = re.compile(rf"\b(?:{_UP}|{_DOWN}|chang\w*|y-?o-?y)\b", re.IGNORECASE)
_PERCENT = re.compile(rf"{_VALUE}\)?\s*(?:%|per\s?cent)", re.IGNORECASE)
_AMOUNT = re.compile(rf"\b(?:by|of)\s+(?:approximately\s+|about\s+|around\s+)?(?:US)?[₹$]?\s*{_VALUE}",
                     re.IGNORECASE)

# Words that say what is measured, or nothing at all, rather than whose it is.
_COMMON = frozenset("""a all an and as at before after by for from in is it its of on or other others our per
    same the their this to total was we were which with overall net gross new number particulars note
    revenue revenues sales profit loss margin margins operating operations segment segments segmental growth
    grew change changes increase decrease expense expenses cost costs income spending expenditure military
    share percentage percent per cent year years yoy fiscal fy ended crore million billion
    dollar dollars rupee rupees subtotal sub usd inr amount value
    values current non basis consolidated standalone statement statements table figure services world whole
    entire stood reached reported rose fell amounted
    north south east west central rest january february march april may june july august september october
    november december company group board gdp cc q1 q2 q3 q4""".split())
# Capitalised only because they open a sentence.
_OPENERS = frozenset("""however while whereas although despite these those there they that here when where
    since during between among compared following according additionally further moreover also both each
    such some many most more less one two three four five what how because if no not but global""".split())
_USA = re.compile(r"\b(?:the\s+)?(?:(?:United States(?: of America)?|USA?|America)\b(?!n)|U\.S\.(?:A\.?)?)")
_UK = re.compile(r"\b(?:the\s+)?(?:(?:United Kingdom|UK|Britain)\b|U\.K\.)")
_OURS = re.compile(r"\b(?:we|our|us|company|company's|group|group's)\b", re.IGNORECASE)
_WHOLE = re.compile(r"\b(?:total|overall|whole|entire|(?:company|group)-wide)\b", re.IGNORECASE)

_LONG = r"(?:the\s+)?(?:fiscal\s+(?:year\s+)?|FY\s*)?"
_DATE = re.compile(rf"\b{_MONTH}\s+\d{{1,2}},?\s+(20\d\d)\b|\b{_MONTH}\s+\d{{1,2}}\b(?!,?\d)")
_SPAN = re.compile(rf"\b(?:from|between)\s+{_LONG}(20\d\d)\s+(?:to|and)\s+{_LONG}(20\d\d)\b|"
                   r"\b(20\d\d)\s?[-–—]\s?((?:20)?\d\d)\b", re.IGNORECASE)
_SINCE = re.compile(rf"\b(?:(?:from|than|since|against|over|versus|vs\.?)\s+(?:(?:in|its|level|levels|that|of)\s+)*"
                    rf"|\bfrom\s+(?:the\s+)?(?:US)?[₹$]?\s*\d[^;]{{0,40}}?"  # from the 33 upheld in 2025
                    rf"|(?:compared|relative)\s+(?:to|with)\b[^.;%]{{0,60}}?){_LONG}(20\d\d)\b", re.IGNORECASE)
_YEAR = re.compile(r"\b(20\d\d)\b")
# A figure for some earlier time that is not named: "compared to 94,397 in the previous year".
_EARLIER = re.compile(r"\b(?:previous|prior|preceding|last|earlier|before)\b", re.IGNORECASE)
_COMPARED = re.compile(r"\b(?:from|than|against|versus|compared\s+(?:to|with))\s+(?:the\s+|an?\s+|estimated\s+)*"
                       r"(?:US)?[₹$]?\s*$", re.IGNORECASE)
_FACT = re.compile(r"(?:Table\.|\w+ statement,)\s+(.+?)(?:\s\([^)]*>[^)]*\)|\s\([A-Z][^)]*\))?\.\s+fiscal 20\d\d:")

# What a percentage is a share of.
_SHARES_OF = (("gdp", re.compile(r"\bGDP\b|gross domestic product|\bburden\b", re.IGNORECASE)),
              ("world", re.compile(r"\b(?:world|global|globally|worldwide)\b", re.IGNORECASE)),
              ("revenue", re.compile(r"\bof\s+(?:[\w'’]+\s+){0,2}revenues?\b", re.IGNORECASE)))
_SHARE = re.compile(r"\b(?:shares?|percentages?|proportion|portion|burden|account(?:s|ed|ing)?|represent\w*|GDP)\b|"
                    r"(?:%|per\s?cent)\s+of\b", re.IGNORECASE)
_TIMES = re.compile(r"\s*times\b", re.IGNORECASE)
_CHANGED_BY = re.compile(r"\bby\s+(?:about\s+|around\s+|approximately\s+)?$", re.IGNORECASE)
_CHANGE_NEXT = re.compile(r"\s*\)?\s*(?:%|per\s?cent)?\s*(?:year-on-year\s+)?"
                          rf"(?:{_UP}|{_DOWN}|growth)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Figure:
    """A figure in a source or a sentence, with whatever the wording makes clear about it."""

    value: Decimal
    owners: tuple[frozenset[str], ...] = ()  # the row and the column in a table; the names in a text
    years: frozenset[str] = frozenset()
    since: frozenset[str] = frozenset()
    change: bool = False
    way: str = ""  # "up" or "down"
    table: bool = False
    part: tuple[bool, ...] = ()  # for each owner: is there a total beside it?
    columns: frozenset[frozenset[str]] = frozenset()  # what else the table has columns for
    earlier: bool = False
    unit: str = ""  # "money" or "percent"
    amount: frozenset[str] = frozenset()  # revenue, net profit and so on, where it is named
    share_of: str = ""  # "gdp", "world", "revenue", or "change" for a percentage change


def _plain(text: str) -> str:
    return _UK.sub("Ukingdom", _USA.sub("Usa", text))


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]{2,}", _plain(text).lower()))


def _label_words(label: str) -> frozenset[str]:
    return frozenset(_words(re.sub(r"\([^)]*\)", " ", label))) - _COMMON


def _names(text: str) -> frozenset[str]:
    """Capitalised names in running text, one word each. A bullet may be stuck to the first."""
    words = re.findall(r"(?<![A-Za-z])[A-ZÀ-ÖØ-Þ][^\W\d_]+(?:-[A-Z][^\W\d_]+)*", _plain(text))
    return frozenset(part for w in words for part in w.lower().split("-")
                     if len(part) > 1) - _COMMON - _OPENERS


def _without_dates(text: str) -> str:
    return _DATE.sub(lambda m: m[1] or " ", text)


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


def _spots(text: str) -> list[tuple[Decimal, int, int, bool]]:
    """Every figure in a sentence, where it stands, and whether it is near words for a change."""
    skipped = [m.span() for m in _SPAN.finditer(text)]
    changes = {m.start(1): m.end() for pattern in (_AMOUNT, _PERCENT) for m in pattern.finditer(text)
               if _MOVED.search(f"{text[max(0, m.start(1) - 90):m.start(1)]} , {text[m.end():m.end() + 40]}")}
    spots = []
    for match in _FIGURE.finditer(text):
        start = match.start()
        if re.fullmatch(r"(?:19|20)\d\d", match[1]) or any(a <= start < b for a, b in skipped):
            continue
        # A lone digit without a unit is usually part of a name, such as "Claude 4".
        bare = len(match[1]) == 1 and start not in changes and not re.match(
            r"\s*(?:%|per\s?cent|crore|[mbt]r?illion)", text[match.end():]) and text[start - 1:start] not in "₹$"
        if bare or _NUMBERED.search(text[:start]):
            continue
        spots.append((Decimal(match[1].replace(",", "")), start, changes.get(start, match.end()),
                      start in changes))
    return spots


def _clauses(text: str, spots: list) -> list[tuple[int, int]]:
    """Cut a sentence where another statement with a figure of its own begins."""
    cuts = [0]
    for mark in re.finditer(r";|\b(?:while|whereas|but)\b|,\s+(?:and\s+)?|\band\b", text):
        if mark[0][0] in ",a":  # "China and India rose": one statement
            if not (any(cuts[-1] <= s[1] < mark.start() for s in spots)
                    and any(s[1] >= mark.end() for s in spots)):
                continue
        cuts.append(mark.end())
    return list(zip(cuts, [*cuts[1:], len(text)]))


def _respectively(text: str, spots: list) -> list[str] | None:
    """What each figure goes with in "China and India rose by 7.4% and 8.9% respectively"."""
    between = [text[a[2]:b[1]] for a, b in zip(spots, spots[1:])]
    if not between or "respectively" not in text.lower() or any(len(b) > 24 or "(" in b for b in between):
        return None
    items = [i for i in re.split(r",\s+(?:and\s+)?|\s+and\s+", text[:spots[0][1]]) if i.strip()]
    return items if len(items) == len(spots) else None


def _unit(text: str, start: int, end: int) -> str:
    if re.match(r"\s*\]?\)?\s*(?:%|per\s?cent)", text[end:], re.IGNORECASE) or re.search(
            r"(?:%|per\s?cent)\s*$", text[start:end], re.IGNORECASE):
        return "percent"
    if re.search(r"[₹$]\s*$", text[:start]) or re.match(r"\s*crore\b", text[end:], re.IGNORECASE):
        return "money"
    return ""


def _share_of(text: str, start: int, end: int, before: int, after: int) -> str:
    """What a percentage is of: said just after it, or else before it ("share of GDP was 40%")."""
    if _CHANGED_BY.search(text[:start]) or _CHANGE_NEXT.match(text[end:]):
        return "change"
    following, leading = text[end:after][:60], text[before:start]
    for part in (following if re.match(r"\s*\)?\s*(?:%|per\s?cent)?\s*of\b", following, re.IGNORECASE) else "",
                 leading if _SHARE.search(leading) else ""):
        found = [(m.start(), name) for name, pattern in _SHARES_OF if (m := pattern.search(part))]
        if found:
            return min(found)[1]
    return ""


def _column_measure(label: str, heading: str) -> tuple[str, str]:
    """The unit and base a table gives a figure, if its row and column agree on one."""
    text = f"{label} | {heading}"
    percent = bool(re.search(r"%|\bper\s?cent(?:age)?\b", text, re.IGNORECASE))
    money = bool(re.search(r"[₹$]|\bcrore\b", text, re.IGNORECASE))
    if percent == money:
        return "", ""
    if money:
        return "money", ""
    if _MOVED.search(text) or "growth" in text.lower():
        return "percent", "change"
    named = [name for name, pattern in _SHARES_OF if _SHARE.search(text.replace("%", "percentage"))
             and pattern.search(text)]
    return "percent", named[0] if len(named) == 1 else ""


def _way_near(text: str, start: int, end: int) -> str:
    """The direction given by the closest word for one, or nothing for "rose to 5"."""
    if re.search(r"\b(?:to|at)\s+(?:an?\s+|estimated\s+)*(?:US)?[₹$]?\s*$", text[:start]):
        return ""
    found = [(start - m.end() if m.end() <= start else m.start() - end + 1, "up" if m[1] else "down")
             for m in _WAY.finditer(text) if m.end() <= start or m.start() >= end]
    return min(found)[1] if found else ""


def _described(text: str) -> list[tuple[Figure, tuple[str, ...]]]:
    """Each figure in a sentence, with the words around it from nearest to widest."""
    spots = _spots(text)
    clauses, listed = _clauses(text, spots), _respectively(text, spots)
    everywhere = _when(text)
    described = []
    for n, (value, start, end, change) in enumerate(spots):
        at = next(i for i, (a, b) in enumerate(clauses) if a <= start < b or i == len(clauses) - 1)
        left, right = clauses[at]
        clause = scope = text[left:right]
        for a, b in reversed(clauses[:at]):  # "Russia rose 5.9%, or 7.5% of GDP": still Russia
            if _names(scope):
                break
            scope = text[a:right]
        if not _names(scope):
            scope = text
        if listed:
            clause = scope = listed[n]
        elif _TIMES.match(text[end:]):  # "the US received 285.9, 23.1 times more than China": the US's
            clause = scope = text
        later = [s[1] for s in spots[n + 1:] if s[3] or not change]
        after = text[end:min([right, *later])]
        about, since = _when(after)
        earlier = not change and not about and bool(_EARLIER.search(after) or _COMPARED.search(text[:start]))
        about = about or _when(clause)[0] or everywhere[0]
        if not since and sum(s[3] for s in spots) == 1:
            since = everywhere[1]
        way = _way_near(text[left:right], start - left, max(end, start + 1) - left) if change else ""
        unit = _unit(text, start, end)
        share_of = _share_of(text, start, end, max([left, *(s[2] for s in spots[:n])]),
                             min([len(text), *(s[1] for s in spots[n + 1:])])) if unit == "percent" else ""
        described.append((Figure(value, (_names(scope),), about, since, change, way, earlier=earlier,
                                 unit=unit, share_of=share_of, amount=measures(clause)),
                          (clause, scope, text)))
    return described


def _numeric(cell: str) -> bool:
    return bool(numbers_in(_YEAR.sub("", _SPAN.sub("", cell))))


def _is_heading(cells: list[str], first: bool) -> bool:
    filled = [c for c in cells[1:] if c.strip()]
    words = [c for c in filled if not _numeric(c) and (re.search(r"[^\W\d_]{2}", c) or _YEAR.search(c))
             and c.strip().lower() not in ("na", "n/a", "nil")]
    return bool(filled) and (len(words) == len(filled) or first and len(words) > len(filled) / 2)


def _row_label(cells: list[str]) -> str:
    """The first cell with words in it: rank numbers may come before the name."""
    return next((c for c in cells if re.search(r"[^\W\d_]{2}", c)), cells[0])


def _in_table(headings: list[str], rows: list[list[str]]) -> Iterable[Figure]:
    def is_total(label: str) -> bool:
        return bool(_WHOLE.search(label)) and not _label_words(label)

    columns = sorted({y for h in headings for y in _YEAR.findall(h)})
    # The first heading, such as "Student", says what the rows are: no figure stands under it.
    named = frozenset(map(_label_words, headings[1:])) - {frozenset()}
    total_row = any(is_total(_row_label(r)) for r in rows)
    total_column = any(map(is_total, headings))
    for cells in rows:
        label = _row_label(cells)
        if headings and len(cells) != len(headings):  # does not line up: nothing is clear
            yield from (Figure(abs(n), change=True) for cell in cells[1:] for n in numbers_in(cell))
            continue
        for heading, cell in zip(headings or [""] * len(cells), cells):
            if cell is cells[0] or cell is label:
                continue
            change = bool(_MOVED.search(label) or _MOVED.search(heading) or "growth" in heading.lower())
            years, since = _when(heading)
            if not years:
                years, since = _when(cells[0])
            if not years and len(columns) == 2:
                years, since = frozenset(columns[1:]), frozenset(columns[:1])
            down = bool(re.match(r"\s*[(\[]?\s*[-−–]\s*\d|\s*\(\s*\d", cell))
            sided = change and not _WAY.search(f"{label} {heading}".replace("more", ""))
            way = ("down" if down else "up") if sided else ""
            unit, share_of = _column_measure(label, heading)
            yield from (Figure(abs(n), (_label_words(label), _label_words(heading)), years, since, change, way,
                               table=True, part=(total_row, total_column), columns=named,
                               unit=unit, share_of=share_of,
                               amount=measures(label) or measures(heading)) for n in numbers_in(cell))


def figures_in(source: str) -> list[Figure]:
    """Every figure a source gives, with whose it is and when, as far as the source says."""
    source = _without_dates(source)
    fact = _FACT.match(source)
    if fact:
        owners = (_label_words(fact[1]),)
        levels, _, stated = source.partition("Change:")
        given = re.findall(rf"fiscal (20\d\d): (?:₹ )?-?{_VALUE}", levels)
        years = sorted({year for year, _ in given})
        way = _way_near(stated, len(stated), len(stated)) if stated else ""
        unit = "money" if "₹" in levels else "percent" if re.search(r"\d\s?%", levels) else ""
        amount = measures(fact[1])
        return [Figure(Decimal(v.replace(",", "")), owners, frozenset([y]), table=True, unit=unit, amount=amount)
                for y, v in given] + [
            Figure(n, owners, frozenset(years[-1:]), frozenset(years[:-1]), True, way, table=True,
                   amount=amount)
            for n in numbers_in(stated)]
    found: list[Figure] = []
    headings: list[str] = []
    rows: list[list[str]] = []
    for line in source.splitlines():
        cells = line.split(" | ")
        if len(cells) > 2:
            if _is_heading(cells, first=not headings):
                found += _in_table(headings, rows)
                headings, rows = cells, []
            else:
                rows.append(cells)
            continue
        before: frozenset[str] = frozenset()
        for sentence in re.split(r"(?<=[.!?])(?<!U\.[SK]\.)\s+(?=[A-Z₹])", line):
            for figure, (_, scope, _) in _described(sentence):
                # "The 24 per cent increase": of whatever the sentence before was about.
                # "Our revenue, helped by Topaz": the company's, whatever else is named.
                owners = frozenset() if _OURS.search(scope) else figure.owners[0] or before
                found.append(replace(figure, owners=(owners,)))
            before = _names(sentence)
    return found + list(_in_table(headings, rows))


def _rows_named(source: str) -> set[frozenset[str]]:
    """Row and column names, to recognise that a sentence is about one of them."""
    fact = _FACT.match(_without_dates(source))
    if fact:
        return {_label_words(fact[1])}
    names = set()
    for line in source.splitlines():
        cells = line.split(" | ")
        if len(cells) > 2:
            names |= {_label_words(c) for c in cells if not _numeric(_without_dates(c))}
    return names


def _mentions(words: Iterable[str], text: str) -> bool:
    """Any of the words, allowing for "German" and "Germany"."""
    present = _words(text)
    return any(w == p or (min(len(w), len(p)) >= 4 and w[:4] == p[:4]) for w in words for p in present)


def _same(claimed: Decimal, given: Decimal) -> bool:
    """Equal, or the given figure rounded to the decimals claimed."""
    exponent = claimed.as_tuple().exponent
    return claimed == given or (given.as_tuple().exponent < exponent < 0
                                and given.quantize(claimed, rounding=ROUND_HALF_UP) == claimed)


def _measures_the_same(claim: Figure, texts: tuple[str, ...], figure: Figure) -> bool:
    """Not a share where the source gives an amount, nor a share of something else."""
    if claim.unit and figure.unit and claim.unit != figure.unit:
        return False
    said = next(filter(None, map(measures, texts)), frozenset())  # the nearest words that name an amount
    if differ(said, figure.amount) or misnamed(texts[0], figure.amount):
        return False
    if claim.unit != "percent" or not figure.share_of:
        return True
    if claim.share_of:
        return claim.share_of == figure.share_of
    # "Spending was 40 per cent": of what? Fine if the sentence or the question says it is a share.
    return figure.share_of == "change" or any(map(_SHARE.search, texts))


def _judged(claims: list, question: str) -> list:
    """A number from the question, as in "above 10 million", is not a finding."""
    asked = numbers_in(question)
    return [claim for claim in claims if claim[0].value not in asked]


def belongs(sentence: str, question: str, cited: list[str], evidence: list[str]) -> bool:
    """False if, everywhere the cited sources give a figure, it is clearly not what the sentence says."""
    claims = _judged(_described(_without_dates(sentence)), question)
    if not claims:
        return True
    given = [figure for source in cited for figure in figures_in(source)]
    rows = {name for source in evidence for name in _rows_named(source)} - {frozenset()}
    names = frozenset().union(*(_names(line) for source in evidence for line in source.splitlines()))
    asked_years = frozenset(_YEAR.findall(question))

    def whose(texts: tuple[str, ...], figure: Figure, axis: int) -> bool:
        owners = figure.owners[axis]
        for text in texts if owners else ():
            if _mentions(owners, text):
                return True
            if figure.table:
                present = _words(text)
                others = figure.columns if axis else rows
                another = any(other <= present and not other & owners for other in others)
            else:
                another = bool((_names(text) & names) - owners)
            if another:
                return False
        clause = texts[0]
        # "Overall margin" for one segment's, in a table that also gives the total.
        return not (owners and figure.part and figure.part[axis] and _WHOLE.search(clause)
                    and not _label_words(clause) - _names(clause))

    def fits(claim: Figure, texts: tuple[str, ...], figure: Figure) -> bool:
        if not all(whose(texts, figure, axis) for axis in range(len(figure.owners))):
            return False
        if not _measures_the_same(claim, texts, figure):
            return False
        said = claim.years or (frozenset() if claim.since else asked_years)
        if figure.years and said and not claim.earlier and not figure.years & (said | claim.since):
            return False
        if not (claim.change and figure.change):
            return True
        if claim.way and figure.way and claim.way != figure.way:
            return False
        return not (figure.since and claim.since and not figure.since & claim.since)

    for claim, texts in claims:
        places = [f for f in given if _same(claim.value, f.value)]
        if claim.change:
            places = [f for f in places if f.change] or places
        if places and not any(fits(claim, (*texts, question), place) for place in places):
            return False
    return True
