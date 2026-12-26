"""An answer must not lose a correct sentence, or keep one that no longer makes sense alone."""

import pytest

from src.agent.verify import Evidence, check_sentences, claimed_figures

INVESTMENT = Evidence("E1", 182, None, (
    "In 2025, the United States was the global leader with nearly $285.9 billion total invested, "
    "23.1 times greater than the amount invested in the next highest country, China ($12.4 billion), "
    "and 48.5 times the amount invested in the United Kingdom ($5.9 billion) (Figure 4.2.8). "
    "In the United States, more than half of total private AI investment was generative AI-related "
    "($163.6 billion)."))
ABOUT = "What does the AI Index say about private AI investment in the United States and China?"


def kept(draft, question=ABOUT):
    return [s.text for s in check_sentences(draft, question, [INVESTMENT])]


@pytest.mark.parametrize("sentence", [
    "The Stanford AI Index reports that U.S. private AI investment reached $285.9 billion in 2025 [E1].",
    "In 2025, U.S. AI investment reached $285.9 billion [E1].",
    "Private AI investment in the U.S.A. was $285.9 billion in 2025 [E1].",
    "The Stanford AI Index reports that U.K. investment was $5.9 billion in 2025 [E1].",
    "In 2025, the United States received nearly $285.9 billion in private AI investment, which was "
    "23.1 times greater than China's $12.4 billion [E1].",
])
def test_a_correct_sentence_is_kept(sentence):
    assert kept(sentence) == [sentence]


@pytest.mark.parametrize("sentence", [
    "The Stanford AI Index reports that U.K. investment reached $285.9 billion in 2025 [E1].",
    "The Stanford AI Index reports that U.S. investment was $12.4 billion in 2025 [E1].",
    "China received $285.9 billion in private AI investment [E1].",
])
def test_a_figure_given_to_the_wrong_country_is_still_removed(sentence):
    assert kept(sentence) == []


WRONG = "China received $285.9 billion in private AI investment [E1]."
ALONE = "Private AI investment is concentrated in a small number of countries [E1]."


@pytest.mark.parametrize("follower", [
    "This figure represents nearly $163.6 billion in generative AI-related investment alone [E1].",
    "However, this comparison leaves out the United Kingdom's $5.9 billion [E1].",
    "It was followed by the United Kingdom with $5.9 billion [E1].",
])
def test_a_sentence_about_a_removed_one_goes_with_it(follower):
    assert kept(f"{WRONG} {follower}") == []
    assert kept(f"{WRONG} {follower} {ALONE}") == [ALONE]
    assert kept(f"{ALONE} {follower}") == [ALONE, follower]  # what it points to is still there


def test_a_sentence_that_stands_alone_stays_after_a_removed_one():
    assert kept(f"{WRONG} {ALONE}") == [ALONE]
    report = "This report puts investment in the United Kingdom at $5.9 billion [E1]."
    assert kept(f"{WRONG} {report}") == [report]


RANKINGS = ("The U.S.-China AI model performance gap has effectively closed. U.S. and Chinese models "
            "have traded places at the top of performance rankings multiple times since early 2025.")
ARENA = ("The United States' substantial lead in 2023 shrank considerably by early 2025, and the "
         "performance gap has remained narrow. As of March 2026, the top U.S. model led the top "
         "Chinese model by 39 points (2.7%).")


def pages(draft, *sources):
    evidence = [Evidence(f"E{n}", page, None, text, document)
                for n, (page, text, document) in enumerate(sources, 1)]
    where = {item.label: item.page for item in evidence}
    return [([where[label] for label in s.labels], s.text)
            for s in check_sentences(draft, "What about the U.S. and China gap?", evidence)]


def test_a_sentence_that_names_the_wrong_page_is_given_the_right_one():
    draft = ("The U.S.-China AI model performance gap has effectively closed, with U.S. and Chinese "
             "models trading places at the top of rankings multiple times since early 2025 [E1]. "
             "As of March 2026, the top U.S. model leads the top Chinese model by 39 points [E1].")
    found = pages(draft, (77, ARENA, "a"), (10, RANKINGS, "a"))
    assert [page for page, _ in found] == [[10], [77]]
    assert "[E2]" in found[0][1] and "[E1]" not in found[0][1]


def test_a_right_page_is_kept_when_another_is_only_slightly_closer():
    draft = "The performance gap has remained narrow [E1]."
    near = "The performance gap has remained narrow since then."
    assert [page for page, _ in pages(draft, (77, ARENA, "a"), (78, near, "a"))] == [[77]]


def test_a_page_is_never_swapped_for_one_in_another_pdf_or_without_the_figures():
    draft = "The top U.S. model led the top Chinese model by 39 points in rankings [E1]."
    bare = "The top U.S. model led the top Chinese model by some points in rankings."
    table = "Points: 39. Top model, U.S., Chinese."
    assert [page for page, _ in pages(draft, (77, table, "a"), (10, bare, "a"))] == [[77]]
    closed = "The performance gap between models has effectively closed at the top of rankings [E1]."
    assert [page for page, _ in pages(closed, (77, ARENA, "a"), (10, RANKINGS, "b"))] == [[77]]


def test_a_page_that_has_the_figure_is_kept_even_if_another_has_more_of_the_words():
    draft = "The company paid 18,653 crore in dividends during the year ended March 31, 2026 [E1]."
    table = "Dividends | 18,653"
    prose = "Dividends of 18,653 crore: the company paid them during the year ended March 31, 2026."
    assert [page for page, _ in pages(draft, (295, table, "a"), (323, prose, "a"))] == [[295]]


MARKS = "Student | Study Hours | IAT | Final Marks\nA | 2 | 58 | 61\nB | 4 | 68 | 71\nC | 6 | 82 | 87"


@pytest.mark.parametrize("draft", [
    "Student B got 71 Final Marks according to source E1 [E1].",
    "According to source E1, student B got 71 Final Marks [E1].",
    "In source E1, student B got 71 Final Marks [E1].",
])
def test_the_name_of_a_source_is_not_a_figure_and_is_not_shown(draft):
    evidence = [Evidence("E1", 2, None, MARKS, "a")]
    [kept] = check_sentences(draft, "What final marks did student B get?", evidence)
    assert kept.text.lower() == "student b got 71 final marks [e1]."


def test_naming_the_source_does_not_let_a_wrong_figure_through():
    evidence = [Evidence("E1", 2, None, MARKS, "a")]
    question = "What final marks did student B get?"
    assert not check_sentences("Student B got 87 Final Marks according to source E1 [E1].", question, evidence)
    assert not check_sentences("Student B got 71 Final Marks according to source E1.", question, evidence)


@pytest.mark.parametrize("draft, right", [
    ("Student B got 71 final marks [E1].", True),
    ("Student B got 61 final marks [E1].", False),  # A's
    ("Student B got 71 [E1].", True),
    ("Student B got 87 [E1].", False),
    ("Student B got 68 final marks [E1].", False),  # B's, but in another test
    ("Student A got 61 and student C got 87 final marks [E1].", True),
    ("The final marks of A, B and C were 61, 71 and 87 [E1].", True),
    ("A total of 87 was the highest final mark [E1].", True),  # not about student A
    ("The highest final marks were 87 [E1].", True),
])
def test_a_figure_belongs_to_the_row_with_that_letter(draft, right):
    evidence = [Evidence("E1", 2, None, MARKS, "a")]
    assert bool(check_sentences(draft, "What final marks did they get?", evidence)) is right


def test_a_figure_also_given_in_the_text_is_not_tied_to_a_lettered_row():
    text = "Class | Votes | Weight\nA | 2 | 1.50\nB | 1 | 0.25\nThe total weighted vote for class B was 1.50 before."
    evidence = [Evidence("E1", 22, None, text, "a")]
    assert check_sentences("Class B had a weighted vote of 1.50 [E1].", "And class B?", evidence)


def test_the_name_of_a_source_is_not_a_lost_figure():
    assert claimed_figures("Class A is selected according to source E1 [E1].") == set()
    assert claimed_figures("In source E2, 58 is listed [E2].") == {58}


def test_only_the_name_of_the_source_is_taken_out():
    evidence = [Evidence("E1", 2, None, MARKS, "a")]
    draft = "According to the table in source E1, student B got 71 final marks [E1]."
    [kept] = check_sentences(draft, "What final marks did student B get?", evidence)
    assert kept.text == "According to the table, student B got 71 final marks [E1]."


def test_a_row_that_is_not_in_the_table_has_no_figures_there():
    evidence = [Evidence("E1", 2, None, MARKS, "a")]
    question = "What final marks did student D get?"
    assert not check_sentences("Student D also achieved 71 final marks [E1].", question, evidence)
    assert check_sentences("In plan D the highest final marks were 87 [E1].", question, evidence)
