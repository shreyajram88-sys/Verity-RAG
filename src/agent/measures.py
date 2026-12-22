"""Which amount is meant: revenue, one of the kinds of profit, a cost, tax, assets and so on.

Only names that are clear are recognised. Anything else counts as not known, which is
never held against a sentence.
"""

import re

# Phrases that contain the name of an amount without being about it.
_NOT_MEANT = re.compile(
    r"statements? of (?:consolidated |standalone )?profit (?:and|or|&) loss|through profit (?:or|and) loss|"
    r"profit (?:or|and) loss account|"
    r"(?:as an? )?(?:%|per\s?cent|percentage|share|proportion) of (?:[\w'’]+ ){0,3}(?:revenues?|sales|profits?|"
    r"income|expenses?|costs?|assets|equity)|"
    r"tax[- ]free|net of tax(?:es)?|unbilled revenues?|post[- ]sales|sales (?:team|force|and marketing)|"
    r"equity (?:shares?|securities|instruments|share capital)|(?:employee |staff )?turnover rate|"
    r"employee turnover|cost[- ]effective\w*|amorti[sz]ed cost|balance sheet", re.IGNORECASE)

# In order: a longer name is taken out before the shorter ones inside it are looked for.
_NAMES = [(re.compile(pattern, re.IGNORECASE), set(meant.split())) for pattern, meant in (
    (r"\bequity and liabilities\b", "assets equity-and-liabilities"),
    (r"\bearnings per share\b|\bEPS\b", "eps"),
    (r"\btotal comprehensive income\b", "comprehensive"),
    (r"\bother comprehensive income\b", "other-comprehensive"),
    (r"\bother income\b", "other-income"),
    (r"\btotal income\b", "total-income"),
    (r"\b(?:profits?|income) before (?:exceptional items? and )?(?:income )?tax(?:es|ation)?\b|\bpre-?tax (?:profits?|"
     r"income)\b|\bPBT\b", "before-tax"),
    (r"\bgross profits?\b", "gross"),
    (r"\boperating (?:profits?|income)\b|\bEBIT\b", "operating"),
    (r"\bnet (?:profits?|income|earnings)\b|\bprofits? (?:for the (?:year|period)|after tax(?:es|ation)?)\b|"
     r"\b(?:post|after)-?tax profits?\b|\bPAT\b", "net"),
    (r"\bfree cash ?flows?\b", "free-cash-flow"),
    (r"\bcash and cash equivalents\b|\bcash balances?\b", "cash"),
    (r"\b(?:net )?(?:operating cash ?flows?|cash ?flows? from operat\w+|cash generated (?:by|from) operat\w+(?: "
     r"activities)?)\b", "operating-cash-flow"),
    (r"\bdividends?\b", "dividend"),
    (r"\bcosts? of (?:sales|revenues?)\b", "cost cost-of-sales"),
    (r"\b(?:before|after) tax(?:es)?\b", ""),
    (r"\btax(?:es)? assets?\b", "tax assets"),
    (r"\btax(?:es)? liabilit(?:y|ies)\b", "tax liabilities"),
    (r"\btax(?:es)? (?:expenses?|costs?|charges?)\b", "tax cost"),
    (r"\b(?:income |deferred |current )?tax(?:es)?\b", "tax"),
    (r"\bprofits?\b|\bearnings\b", "profit"),
    (r"\brevenues?\b|\bsales\b|\bturnover\b", "revenue"),
    (r"\b(?:costs?|expens\w+|expenditures?|spen[dt]\w*)\b", "cost"),
    (r"\bliabilit(?:y|ies)\b", "liabilities"),
    (r"\bnet assets\b|\bnet worth\b|\bshareholders['’]? (?:funds|equity)\b", "equity"),
    (r"\bassets?\b", "assets"),
    (r"\bequity\b", "equity"),
)]
_KINDS_OF_PROFIT = {"before-tax", "gross", "operating", "net"}
_ALSO_CALLED = re.compile(r"\((?:[^()]*\b)?(?:referred to as|known as|called|i\.e\.,?|or)\s+([^()]+)\)", re.IGNORECASE)


def measures(text: str) -> frozenset[str]:
    """The amounts a text names. Empty when it names none that are recognised."""
    text, found = _NOT_MEANT.sub(" ; ", text), set()
    for pattern, meant in _NAMES:
        text, times = pattern.subn(" ; ", text)
        if times:
            found |= meant
    return frozenset(found)


def _agree(one: str, other: str) -> bool:
    if one == other:
        return True
    # "Profit" on its own may be any of them, but profit before tax is not net profit.
    return "profit" in (one, other) and bool({one, other} & _KINDS_OF_PROFIT)


def differ(said: frozenset[str], given: frozenset[str]) -> bool:
    """True only if both are known and nothing in one can be the other."""
    return bool(said and given) and not any(_agree(a, b) for a in said for b in given)


def misnamed(text: str, given: frozenset[str]) -> bool:
    """"Profit before tax (often referred to as operating profit)": the second name is wrong."""
    return any(differ(measures(match[1]), given) for match in _ALSO_CALLED.finditer(text))
