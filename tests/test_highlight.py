"""The page must show where an answer came from, even when the wording differs."""

import pymupdf
import pytest

from src.api.highlight import find_evidence, mark_page

INTERVIEW = """I think the danger of AI is much greater than the danger of nuclear warheads.
Nobody would suggest that we let anyone build nuclear warheads if they want.
The weather in Austin was pleasant that day.
We should settle Mars so that enough of a seed of human civilization survives.
Tickets for the evening were sold out."""


def page_of(text, size=11):
    document = pymupdf.open()
    page = document.new_page()
    page.insert_textbox((50, 50, 540, 780), text, fontsize=size)
    page.document = document  # keep it alive
    return page


def found(page, claims, figures=()):
    return " | ".join(p.text for p in find_evidence(page, claims, list(figures)).passages)


def test_a_sentence_without_figures_is_highlighted():
    text = found(page_of(INTERVIEW), ["Musk stated that AI is a greater danger than nuclear warheads."])
    assert "danger of AI is much greater" in text
    assert "weather" not in text and "Tickets" not in text


def test_reworded_text_still_finds_the_related_sentence():
    text = found(page_of(INTERVIEW), ["He wants settlements on Mars to help civilization survive."])
    assert "settle Mars" in text and "weather" not in text


def test_an_answer_drawn_from_two_places_marks_both():
    text = found(page_of(INTERVIEW), [
        "AI is more dangerous than nuclear warheads.", "Humans should settle Mars."])
    assert "danger of AI" in text and "settle Mars" in text


def test_close_and_loose_matches_are_told_apart():
    page = page_of(INTERVIEW)
    assert find_evidence(page, ["The danger of AI is much greater than nuclear warheads."], []).close
    loose = find_evidence(page, ["Several people discussed pleasant architecture downtown yesterday."], [])
    assert loose.passages and not loose.close  # shows what little is related, and says so


def test_nothing_related_highlights_nothing():
    evidence = find_evidence(page_of(INTERVIEW), ["Quarterly dividends doubled."], [])
    assert evidence.passages == [] and evidence.top is None


def test_a_table_row_is_marked_with_its_figure():
    document = pymupdf.open()
    page = document.new_page()
    for n, (label, value) in enumerate([("Revenue from operations", "1,78,650"),
                                        ("Employee expenses", "95,094"), ("Finance cost", "416")]):
        page.insert_text((60, 100 + 24 * n), label)
        page.insert_text((400, 100 + 24 * n), value)
    evidence = find_evidence(page, ["Revenue from operations was 1,78,650 crore."], ["1,78,650"])
    assert "Revenue from operations" in evidence.passages[0].text
    assert len(evidence.figures) == 1
    assert "Employee" not in found(page, ["Revenue from operations was 1,78,650 crore."])


def test_a_figure_is_matched_whole_and_nearest_the_passage():
    page = page_of("Growth was 12.9 per cent in Asia.\nSpending rose by 2.9 per cent worldwide.\n"
                   "Tourism fell 2.9 per cent.")
    evidence = find_evidence(page, ["Worldwide spending rose 2.9 per cent."], ["2.9"])
    assert len(evidence.figures) == 1
    assert evidence.figures[0].y0 == pytest.approx(evidence.passages[0].rects[0].y0, abs=2)


def test_top_says_how_far_down_the_page_to_look():
    page = page_of("\n".join(["Filler line about nothing."] * 40) + "\nThe reactor uses thorium fuel.")
    assert find_evidence(page, ["The reactor uses thorium."], []).top > 0.5


def test_marking_changes_the_picture_only_when_something_matches():
    def picture(claims):
        page = page_of(INTERVIEW)
        mark_page(page, find_evidence(page, claims, []))
        return page.get_pixmap().tobytes()

    assert picture(["AI is a greater danger than nuclear warheads."]) != picture([])
    assert picture(["Quarterly dividends doubled."]) == picture([])


def test_a_scanned_page_has_no_text_to_mark():
    page = pymupdf.open().new_page()
    evidence = find_evidence(page, ["Anything at all"], ["5"])
    assert not evidence.has_text and not evidence.passages


def test_a_sentence_stored_as_separate_lines_is_marked_whole():
    page = pymupdf.open().new_page()
    for n, line in enumerate(["This is extremely important. I think the danger of AI is much",
                              "greater than the danger of nuclear warheads, by a lot."]):
        page.insert_text((60, 100 + 20 * n), line)
    assert len({w[5] for w in page.get_text("words")}) == 2  # each line is its own block
    [passage] = find_evidence(page, ["The danger of AI is greater than nuclear warheads."], []).passages
    assert passage.text == ("I think the danger of AI is much greater than the danger of "
                            "nuclear warheads, by a lot.")


def test_a_running_title_is_not_evidence():
    document = pymupdf.open()
    for body in ("He talked about rockets and tunnels.", "Another page entirely."):
        page = document.new_page()
        page.insert_text((60, 100), body)
        page.insert_text((60, 800), "Elon Musk transcript: an honest appraisal")
    text = found(document[0], ["Elon Musk talked about rockets."])
    assert "rockets" in text and "appraisal" not in text


def test_marks_follow_a_sideways_page():
    page = page_of("\n".join(["Filler line about nothing."] * 40) + "\nThe reactor uses thorium fuel.")
    upright = find_evidence(page, ["The reactor uses thorium."], [])
    page.set_rotation(90)
    turned = find_evidence(page, ["The reactor uses thorium."], [])
    assert turned.passages[0].text == upright.passages[0].text
    # The bottom of the upright page is the left of the turned one.
    assert turned.passages[0].rects[0].x0 < page.rect.width / 2
    mark_page(page, turned)


def test_marks_stand_out_on_dark_paper():
    def brightness(marked):
        page = pymupdf.open().new_page()
        page.draw_rect(page.rect, fill=(0.05, 0.42, 0.40))
        page.insert_text((60, 100), "Investment in AI reached a record.", color=(1, 1, 1))
        if marked:
            mark_page(page, find_evidence(page, ["AI investment reached a record."], []))
        red, green, _ = page.get_pixmap().pixel(62, 104)  # beside the letters
        return red + green

    assert brightness(True) > brightness(False) + 40
