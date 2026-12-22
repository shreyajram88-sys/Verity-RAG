"""Which documents a question is about, when several are loaded.

A ticked selection always wins. Otherwise: a document named in the question,
then the company accounts for "consolidated"/"standalone", then whichever
document most search results come from. None means search them all.
"""

import re
from collections import Counter

# Words in file names that say what kind of document it is, not which one.
_GENERIC = frozenset("annual report reports global world index military expenditure risk risks "
                     "interview transcript speech pdf the and of on in ai fact sheet".split())
_MAJORITY = 5  # of the top eight results


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 2}


def named_documents(question: str, documents: list[dict]) -> list[str]:
    """Documents whose file name shares a distinctive word with the question."""
    asked = _words(question)
    return [d["document_id"] for d in documents
            if asked & (_words(d["name"].rsplit(".", 1)[0]) - _GENERIC)]


def choose_documents(question: str, index, selected: list[str] | None = None) -> list[str] | None:
    if selected:
        return selected
    documents = getattr(index, "documents", lambda: [])()
    if len(documents) < 2:
        return None

    asked = _words(question)
    if named := named_documents(question, documents):
        return named

    if asked & {"consolidated", "standalone"}:
        accounts = [d["document_id"] for d in documents
                    if index.statement_cells([d["document_id"]])]
        if accounts:
            return accounts

    hits = index.search(question, mode="hybrid", limit=8, prefer_statements=False)
    if hits:
        document_id, count = Counter(h.document_id for h in hits).most_common(1)[0]
        if count >= min(_MAJORITY, len(hits)):
            return [document_id]
    return None
