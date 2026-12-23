"""Labels around a figure: its unit, year and row, as printed in real reports."""

import pymupdf
import pytest

from src.ingestion.pipeline import introduced, printed_caption
from src.ingestion.tables import (extract_cells, percentages_above, period_of, settle_header,
                                  table_chunks)
from src.ingestion.text import caption_unit, find_unit, parse_number


def units(header, rows, default="crore"):
    return [c.unit for c in extract_cells(header, rows, default)]


@pytest.mark.parametrize("text, unit", [
    ("% of shareholding", "%"), ("Standalone % change", "%"), ("Fiscal 2026 % (B / A)", "%"),
    ("As at March 31, 2026 % held", "%"), ("Percentage of holding", "%"),
    ("needs to spend at least 2% of its average net profit", None), ("5 % debentures", None),
    ("As at March 31, 2026 In million", "million"), ("Amount in USD", "US$"),
    ("Spending ($ b.), 2025", "billion US$"), ("Fiscal 2026 (in kl)", "kilolitres"), ("In US$ million", "US$ million"),
])
def test_units_named_in_headings(text, unit):
    assert find_unit(text) == unit


@pytest.mark.parametrize("raw", ["060408", "00041245"])
def test_a_registration_number_is_not_a_figure(raw):
    assert parse_number(raw) is None


def test_zero_and_decimals_are_still_figures():
    assert [str(parse_number(v)) for v in ("0", "0.44%", "0.00000114")] == ["0", "0.44", "0.00000114"]


def test_a_percentage_column_beats_the_table_and_the_row():
    header = ["Particulars", "Holding", "% of shareholding", "Standalone % change"]
    assert units(header, [["Income tax (In ₹ crore)", "12", "100", "8.5"]]) == ["crore", "%", "%"]


def test_a_million_column_beside_a_crore_column():
    header = ["Particulars", "2026 In million", "2026 In ₹ crore"]
    assert units(header, [["In Danish Krone", "50", "73"]]) == ["million", "crore"]


def test_counts_years_and_codes_are_not_money():
    header = ["Name", "Male Number", "Weighted average remaining contractual life",
              "Pin code of the property", "Director Identification Number (DIN)"]
    rows = [["A", "51,073", "1.19", "500034", "10166891"]]
    assert [(c.column, c.unit) for c in extract_cells(header, rows, "crore")] == [
        (header[1], None), (header[2], None)]


def test_a_count_under_a_percentage_heading_is_a_count():
    header = ["Category", "% of employees covered by Total (A)", "% of employees covered by Number (B)",
              "% of employees covered by % (B / A)"]
    assert units(header, [["Male", "1,98,969", "1,97,000", "99"]], None) == [None, None, "%"]


def test_share_prices_are_rupees_and_ads_prices_are_dollars():
    assert units(["Particulars", "2026"], [["Weighted average share price of options", "1,471"]]) == ["₹"]
    header = ["Particulars", "Equity Shares-RSU", "ADS-RSU"]
    assert units(header, [["Exercise price (₹) / ($ ADS)", "5.00", "0.10"]], None) == ["₹", "US$"]


def test_an_intensity_is_not_a_volume():
    header = ["Parameter", "Fiscal 2026 (in kl)"]
    rows = [["Total volume of water withdrawal", "21,25,432"],
            ["Water intensity per rupee of turnover", "0.00000114"],
            ["Water intensity in terms of physical output (kilolitres / FTE)", "5.76"]]
    assert units(header, rows, None) == ["kilolitres", "kilolitres per rupee", "kilolitres / FTE"]


def test_the_unit_column_may_be_a_request():
    header = ["Parameter", "Please specify unit", "Fiscal 2026"]
    assert units(header, [["NOx", "Kg", "26,522"]], None) == ["Kg"]


@pytest.mark.parametrize("header, fixed, unit", [
    (["Particulars", "As at March 31, 2026", "(In %) As at March 31, 2025"],
     ["Particulars", "As at March 31, 2026", "As at March 31, 2025"], "%"),
    (["Particulars", "Land", "(In ₹ crore) Total"], ["Particulars", "Land", "Total"], "crore"),
    (["Particulars", "Year ended March 31, 2026", "(In ₹) Year ended March 31, 2025"],
     ["Particulars", "Year ended March 31, 2026", "Year ended March 31, 2025"], "₹"),
    # A date broken over two columns.
    (["Particulars", "(In ₹ crore) As at March 2026", "(In ₹ crore) 31, 2025"],
     ["Particulars", "As at March 31, 2026", "As at March 31, 2025"], "crore"),
    # A unit that belongs to one column stays there.
    (["Name", "Share in profit Amount (In ₹ crore)"],
     ["Name", "Share in profit Amount (In ₹ crore)"], None),
    (["Name", "No. of shares", "(In %) Change"], ["Name", "No. of shares", "(In %) Change"], None),
])
def test_a_caption_above_the_last_column_is_for_the_whole_table(header, fixed, unit):
    settled, rows, _, found = settle_header(header, [["A"] + ["1"] * (len(header) - 1)], None)
    assert (settled, found) == (fixed, unit) and len(rows) == 1


def test_an_opening_balance_read_as_part_of_the_heading_is_a_row():
    header = ["Particulars Balance as at April 1, 2024", "Equity share capital (1) 2,071",
              "Capital reserve 54", "Other reserves (3) 22", "Non-controlling interest (276)"]
    settled, rows, styles, _ = settle_header(header, [["Profit", "-", "-", "-", "37"]], [(2, 60)])
    assert settled == ["Particulars", "Equity share capital (1)", "Capital reserve",
                       "Other reserves (3)", "Non-controlling interest"]
    assert rows[0] == ["Balance as at April 1, 2024", "2,071", "54", "22", "(276)"]
    assert len(styles) == len(rows) == 2


def test_years_and_levels_in_headings_are_not_an_opening_balance():
    header = ["Particulars", "As at March 31, 2026", "As at March 31, 2025", "Level 3"]
    assert settle_header(header, [["A", "1", "2", "3"]], None)[0] == header


def test_a_row_name_broken_inside_brackets_is_joined():
    rows = [["Employee stock compensation expense (Refer to", "", ""], ["Note 2.12)", "785", "712"]]
    _, joined, styles, _ = settle_header(["Particulars", "2026", "2025"], rows, [(2, 60), (2, 60)])
    assert joined == [["Employee stock compensation expense (Refer to Note 2.12)", "785", "712"]]
    assert len(styles) == 1


@pytest.mark.parametrize("caption, period", [
    ("The changes in the carrying value for the year ended March 31, 2026 are as follows:",
     "Year ended March 31, 2026"),
    ("The foreign currency risk as at March 31, 2025 is as follows:", "As at March 31, 2025"),
    ("Assets leased as at March 31, 2026 and March 31, 2025 are as follows:", None),
    ("Credit exposure", None),
])
def test_the_period_comes_from_the_sentence_above(caption, period):
    assert period_of(caption, ["Particulars", "Euro", "Total"], [["Net assets", "1", "2"]]) == period


def test_a_period_in_the_columns_or_rows_is_enough():
    caption = "Figures as at March 31, 2026 are as follows:"
    assert period_of(caption, ["Particulars", "2025"], [["A", "1"]]) is None
    assert period_of(caption, ["Particulars", "Retail"], [["2026", "1"]]) is None


def test_the_period_is_kept_with_the_figure_and_in_the_text():
    header, rows = ["Particulars", "Euro"], [["Assets", ""], ["Net assets", "10,443"]]
    cell = extract_cells(header, rows, "crore", period="As at March 31, 2026")[0]
    assert cell.section == "As at March 31, 2026 > Assets"
    chunk = table_chunks(header, rows, "In crore", 100, lambda t: len(t.split()),
                         period="As at March 31, 2026")[0]
    assert "\nAs at March 31, 2026\n" in chunk


@pytest.mark.parametrize("text, unit", [
    ("(In %)", "%"), ("(In ₹)", "₹"), ("(In ₹ crore, except as otherwise stated)", "crore"),
    ("Revenue rose (in ₹ crore) this year", None), ("Goodwill", None),
])
def test_only_a_line_of_its_own_is_a_caption(text, unit):
    assert caption_unit(text) == unit


def test_nil_and_na_do_not_name_a_row():
    header = ["Sl. No.", "Preceding financial year(s)", "Amount spent", "Date of transfer"]
    cells = extract_cells(header, [["1", "2023", "0.08", "NA"]], "crore")
    assert [(c.row, c.column) for c in cells] == [("2023", "Amount spent")]


@pytest.mark.parametrize("sentence, columns, value, unit", [
    ("Percentage of input material sourced from suppliers", ["Fiscal 2026"], "39.38", "%"),
    ("4. Percentage of input material sourced from suppliers", ["Fiscal 2026"], "39.38", "%"),
    ("Wages paid in the following locations, as % of total wage cost", ["Fiscal 2026*"], "7.1", "%"),
    ("Percentage of input material sourced from suppliers", ["Fiscal 2026"], "3,938", None),
    ("Percentage of staff trained", ["Number trained"], "39", None),
    ("The company spends 2% of its profit", ["Fiscal 2026"], "39", None),
])
def test_percentages_named_in_the_sentence_above(sentence, columns, value, unit):
    assert percentages_above(sentence, ["Location", *columns], [["Urban", value]]) == unit


@pytest.mark.parametrize("text, unit", [
    ("Total (in billions of USD)", "billion US$"), ("Median (in thousands of US dollars)", "thousand US$"),
    ("Total per 100,000 inhabitants (in thousands)", "thousand"),
])
def test_scaled_units(text, unit):
    assert find_unit(text) == unit


def test_a_heading_ends_when_a_row_returns_to_its_indent():
    rows = [["Interest income at fair value", "", ""], ["Debentures", "1,029", "1,005"],
            ["Exchange gains", "2,842", "478"]]
    styles = [(2, 60), (2, 75), (2, 60)]
    cells = extract_cells(["Particulars", "2026", "2025"], rows, "crore", styles)
    assert [(c.row, c.section) for c in cells][::2] == [
        ("Debentures", "Interest income at fair value"), ("Exchange gains", "")]


def test_a_heading_in_another_style_keeps_its_unindented_rows():
    rows = [["Current", "", ""], ["Prepaid", "1", "2"], ["Advances", "3", "4"]]
    cells = extract_cells(["Particulars", "2026", "2025"], rows, "crore", [(0, 60), (2, 60), (2, 60)])
    assert {c.section for c in cells} == {"Current"}


def test_two_columns_read_as_one_are_separated():
    header = ["Particulars", "Category of asset Land", "Category of asset Buildings Computers", "Total"]
    rows = [["Balance", "534", "2,266", "503 3,303"], ["Additions", "-", "430", "353 783"],
            ["Deletions", "-", "(181)", "(207) (388)"]]
    settled, fixed, _, _ = settle_header(header, rows, None)
    assert settled == ["Particulars", "Category of asset Land", "Category of asset Buildings",
                       "Category of asset Computers", "Total"]
    assert fixed[1] == ["Additions", "-", "430", "353", "783"]


def test_two_years_read_as_one_column_are_separated():
    header = ["Particulars", "(In %) Year ended March 31, 2026 2025"]
    rows = [["Top five", "12.9 13.2"], ["Top ten", "20.5 20.5"]]
    settled, fixed, _, unit = settle_header(header, rows, None)
    assert settled == ["Particulars", "Year ended March 31, 2026", "Year ended March 31, 2025"]
    assert (fixed[0], unit) == (["Top five", "12.9", "13.2"], "%")


def test_a_joined_column_that_cannot_be_named_is_left_alone():
    header, rows = ["Particulars", "Amount"], [["A", "1 2"], ["B", "3 4"]]
    assert settle_header(header, rows, None)[:2] == (header, rows)


def test_thousands_printed_with_a_space():
    header = ["Country", "Spending ($ b.), 2025"]
    cells = extract_cells(header, [["World", "2 887"], ["Chad", "0.4"]], None)
    assert [(c.value, c.number) for c in cells] == [("2 887", "2887"), ("0.4", "0.4")]
    # Where the table writes 3,303, "353 783" is two figures.
    assert [c.value for c in extract_cells(header, [["A", "353 783"], ["B", "3,303"]], None)] == ["3,303"]


def test_a_share_description_is_a_note_not_a_heading():
    rows = [["Investments in subsidiaries", "", ""], ["Green Forum", "1", "1"],
            ["10,00,000 (10,00,000) shares ₹10 per share, fully paid up", "", ""],
            ["Turkey Limited", "79", "79"], ["Nil (2,94,500) shares AR$ 100 per share, fully paid up", "", ""],
            ["Thailand Limited", "13", "13"]]
    cells = extract_cells(["Particulars", "2026", "2025"], rows, "crore")
    assert {(c.section, c.unit) for c in cells} == {("Investments in subsidiaries", "crore")}


def test_a_bracketed_remark_is_not_a_heading():
    rows = [["Contingent liabilities:", "", ""], ["Claims", "1,944", "1,772"],
            ["[Amount paid to authorities ₹2,399 crore (₹3,815 crore)]", "", ""], ["Other", "2", "3"]]
    cells = extract_cells(["Particulars", "2026", "2025"], rows, "crore")
    assert {c.section for c in cells} == {"Contingent liabilities:"}


def test_a_row_name_running_on_into_brackets_is_joined():
    rows = [["Estimated amount of contracts not provided for", "", ""],
            ["(net of advances and deposits)", "1,070", "868"], ["(Return) / loss on assets", "4", "5"]]
    _, fixed, _, _ = settle_header(["Particulars", "2026", "2025"], rows, None)
    assert [row[0] for row in fixed] == [
        "Estimated amount of contracts not provided for (net of advances and deposits)",
        "(Return) / loss on assets"]


@pytest.mark.parametrize("last", ["₹ crore) As at March 31, 2025", "(In ₹ crore) As at March 31, 2025"])
def test_the_group_name_hidden_by_a_caption_is_put_back(last):
    header = ["Particulars", "Gratuity As at March 31, 2026", "Gratuity As at March 31, 2025",
              "Pension As at March 31, 2026", last]
    assert settle_header(header, [["Transfer", "3", "5", "1", "2"]], None)[0][-1] == \
        "Pension As at March 31, 2025"


def test_the_end_of_a_heading_read_into_the_first_row_is_put_back():
    header = ["Name", "Liabilities (excluding capital and reserves", "Turnover"]
    settled, rows, _, _ = settle_header(header, [["BPM", "and surplus) 2,326", "9"], ["Two", "7", "8"]], None)
    assert settled[1] == "Liabilities (excluding capital and reserves and surplus)"
    assert rows[0] == ["BPM", "2,326", "9"]


def test_a_year_column_is_not_a_figure():
    cells = extract_cells(["State", "Year", "Schools"], [["Ohio", "2022", "15"]], None)
    assert [c.value for c in cells] == ["15"]


def test_a_caption_the_reader_missed_is_read_from_the_page():
    page = pymupdf.open().new_page()
    page.insert_text((300, 100), "(In %)", fontsize=8)
    page.insert_text((60, 100), "(In US$ million)", fontsize=8)   # above the other column's table
    page.insert_text((300, 300), "(In US$)", fontsize=8)
    assert printed_caption(page, pymupdf.Rect(200, 106, 400, 200)) == "%"
    assert printed_caption(page, pymupdf.Rect(200, 160, 400, 250)) is None  # too far above
    assert printed_caption(page, pymupdf.Rect(200, 290, 400, 390)) is None  # inside the heading


@pytest.mark.parametrize("sentence, own", [
    ("The summary of grants is as follows:", True), ("", False), ("2.24 Related parties", False)])
def test_a_table_with_its_own_introduction_is_not_a_continuation(sentence, own):
    assert introduced(sentence) is own


def test_a_list_marker_is_not_the_rest_of_a_row_name():
    rows = [["Water withdrawal by source (in kilolitres)", "", ""], ["(i) Surface water", "1", "2"],
            ["(ii) Groundwater", "3", "4"]]
    cells = extract_cells(*settle_header(["Parameter", "2026", "2025"], rows, None)[:2], None)
    assert {(c.section, c.unit) for c in cells} == {
        ("Water withdrawal by source (in kilolitres)", "kilolitres")}


def test_a_preferred_stock_description_is_a_note():
    rows = [["Whoop Inc", "12", "9"], ["2,28,501 (2,28,501) Preferred Stock, fully paid up, par value ₹10", "", ""],
            ["Other", "3", "4"]]
    assert {c.section for c in extract_cells(["Particulars", "2026", "2025"], rows, "crore")} == {""}


def test_a_group_name_covers_both_years_below_it():
    header = ["Particulars", "Gratuity Year ended 2026", "Year ended 2025",
              "(In ₹ Pension Year ended March 31, 2026", "crore) Year ended March 31, 2025"]
    assert settle_header(header, [["Loss", "1", "2", "3", "4"]], None)[0] == [
        "Particulars", "Gratuity Year ended 2026", "Gratuity Year ended 2025",
        "Pension Year ended March 31, 2026", "Pension Year ended March 31, 2025"]


def test_columns_of_different_kinds_are_not_given_a_group_name():
    header = ["Particulars", "Total As at March 31, 2026", "As at March 31, 2025", "Change"]
    assert settle_header(header, [["Loss", "1", "2", "3"]], None)[0] == header


def test_a_caption_cut_around_the_group_name_is_still_read():
    header = ["Particulars", "(In Pension As at March 31, 2026", "%) Pension As at March 31, 2025"]
    settled, _, _, unit = settle_header(header, [["Bonds", "21", "30"]], None)
    assert settled[1:] == ["Pension As at March 31, 2026", "Pension As at March 31, 2025"]
    assert unit == "%"


def test_equivalent_shares_are_counted_not_priced():
    assert units(["Particulars", "2026"], [["Effect of dilutive common equivalent shares", "72,93,423"]]) == [None]
