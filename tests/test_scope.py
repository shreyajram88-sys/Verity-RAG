"""With several PDFs loaded, one question must not borrow another document's facts."""

from src.agent.answer import Answerer
from src.agent.scope import choose_documents
from src.retriever.index import Hit

DOCUMENTS = [
    {"document_id": "inf", "name": "infosys_annual_report.pdf"},
    {"document_id": "sip", "name": "sipri_military_expenditure_2025.pdf"},
    {"document_id": "musk", "name": "elon_musk_sxsw_interview.pdf"},
]


def hit(document, page=1):
    return Hit(f"{document}-{page}", document, page, None, "text", None, None,
               f"text of {document} page {page}", 1.0)


class Library:
    """Search returns the given documents in order, honouring a restriction."""

    def __init__(self, ranking):
        self.ranking, self.prompts = ranking, []

    def documents(self):
        return DOCUMENTS

    def search(self, question, documents=None, limit=8, **kwargs):
        found = [hit(d, n) for n, d in enumerate(self.ranking, 1)
                 if documents is None or d in documents]
        return found[:limit]

    def subject(self, documents=None):
        return "Infosys Limited" if documents == ["inf"] else None

    def page_cells(self, pages):
        return []

    def statement_cells(self, documents=None):
        if documents is not None and "inf" not in documents:
            return []
        return [{"row": "Total expenses", "column": "Year ended March 31, 2026",
                 "value": "1,41,688", "number": "141688", "unit": "crore", "basis": "consolidated",
                 "page": 287, "printed_page": 318, "reliable": 1, "section": "",
                 "document_id": "inf"}]


def test_a_document_named_in_the_question_is_the_only_one_searched():
    library = Library(["inf"] * 8)
    assert choose_documents("What does SIPRI say about spending?", library) == ["sip"]
    assert choose_documents("What did Elon Musk say about AI?", library) == ["musk"]


def test_generic_words_in_a_file_name_do_not_count_as_naming_it():
    library = Library(["inf"] * 8)
    assert choose_documents("What was the annual report expenditure?", library) == ["inf"]


def test_the_document_most_results_come_from_is_chosen():
    assert choose_documents("Who spends most?", Library(["sip"] * 6 + ["inf"] * 2)) == ["sip"]
    assert choose_documents("Compare risks", Library(["sip", "musk"] * 4)) is None


def test_standalone_and_consolidated_mean_the_company_accounts():
    library = Library(["sip"] * 8)
    assert choose_documents("What were consolidated total expenses?", library) == ["inf"]


def test_a_ticked_selection_is_respected():
    assert choose_documents("What does SIPRI say?", Library(["inf"]), ["musk"]) == ["musk"]


def test_another_documents_accounts_are_not_offered_as_evidence():
    seen = []
    library = Library(["sip"] * 8)
    Answerer(library, lambda s, u: seen.append((s, u)) or "NOT_IN_DOCUMENT").answer(
        "What were total expenses?")
    system, user = seen[0]
    assert "1,41,688" not in user and "Infosys" not in system


def test_sources_are_labelled_by_document_only_when_there_are_several():
    seen = []
    for ranking in (["sip"] * 8, ["sip", "musk"] * 4):
        Answerer(Library(ranking), lambda s, u: seen.append(u) or "NOT_IN_DOCUMENT").answer("Risks?")
    assert "document=" not in seen[0]
    assert 'document="elon_musk_sxsw_interview.pdf"' in seen[1]
