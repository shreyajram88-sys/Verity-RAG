"""An answer must not lose a correct sentence, or keep one that no longer makes sense alone."""

import pytest

from src.agent.verify import Evidence, check_sentences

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
