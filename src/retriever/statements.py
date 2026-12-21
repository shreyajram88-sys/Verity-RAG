"""Which chunks are primary financial statements, and which questions want them.

Annual reports repeat headline figures on many pages, in wordier form. For a
question about a figure, the balance sheet, profit and loss and cash flow
statements are the authoritative source, so they get their own place in ranking.
"""

import re

_STATEMENT = re.compile(r"Balance Sheet|Statement of (?:Profit and Loss|Cash Flows)", re.IGNORECASE)
_FIGURE = re.compile(
    r"revenue|income|expense|profit|assets?\b|liabilit|equity|cash|goodwill|receivable|payable|"
    r"dividends? (?:was |were )?paid|\btax|balance sheet", re.IGNORECASE)


def is_statement(chunk: dict) -> bool:
    """A table on a page headed as one of the three primary statements."""
    return bool(chunk["type"] == "table" and chunk["basis"]
                and _STATEMENT.search(chunk["text"].split("\n", 1)[0]))


def wanted_bases(question: str) -> list[str]:
    """The statements a figure question should draw on; none for other questions.

    Consolidated figures are the default, as readers mean the group unless they say otherwise.
    """
    if not _FIGURE.search(question):
        return []
    lowered = question.lower()
    named = [basis for basis in ("consolidated", "standalone") if basis in lowered]
    return named or ["consolidated"]
