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
