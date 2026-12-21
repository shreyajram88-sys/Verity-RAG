"""Table rows must keep their section, column, unit and sign."""

from decimal import Decimal

import pytest

from src.ingestion.tables import extract_cells, table_chunks
from src.ingestion.text import clean, find_unit, parse_number


def by_key(cells):
    return {(c.section, c.row, c.column): c for c in cells}


@pytest.mark.parametrize("raw, number", [
    ("1,62,990", Decimal("162990")), ("(8,648)", Decimal("-8648")),
    ("11,483 (3)", Decimal("11483")), ("11,483(3)", Decimal("11483")),
    ("22.1%", Decimal("22.1")), ("₹ 1,800", Decimal("1800")),
    ("-", None), ("–", None), ("", None), ("2.4.1 and 2.1", None), ("Nil", None),
])
def test_parse_number(raw, number):
    assert parse_number(raw) == number


def test_rupee_glyph_is_restored():
    assert clean("In ` crore,\n  except") == "In ₹ crore, except"


@pytest.mark.parametrize("text, unit", [
    ("(In ₹ crore, except per equity share data)", "crore"),
    ("In US$ million, except per equity share data", "US$ million"),
    ("Basic earnings per share (in ₹)", "₹"),
    ("Segmental operating margin (%)", "%"),
    ("Particulars", None),
])
def test_find_unit(text, unit):
    assert find_unit(text) == unit


def test_section_rows_qualify_identical_labels():
    header = ["Particulars", "Financial Services", "Total"]
    rows = [["Segmental revenues"] * 3,
            ["2026", "49,908", "1,78,650"],
            ["Segmental operating margin (%)"] * 3,
            ["2026", "25.3", "23.7"]]
    cells = by_key(extract_cells(header, rows, "crore"))
    revenue = cells[("Segmental revenues", "2026", "Financial Services")]
    margin = cells[("Segmental operating margin (%)", "2026", "Financial Services")]
    assert (revenue.value, revenue.unit) == ("49,908", "crore")
    assert (margin.value, margin.unit) == ("25.3", "%")


def test_note_column_is_not_a_value_and_dashes_are_skipped():
    header = ["Particulars", "Note", "2026", "2025"]
    rows = [["Tax expense:", "", "", ""], ["Impact of Labour Codes", "2.20", "1,289", "-"]]
    cells = extract_cells(header, rows, "crore")
    assert [(c.section, c.row, c.column, c.value) for c in cells] == [
        ("Tax expense:", "Impact of Labour Codes", "2026", "1,289")]


def test_repeated_header_row_switches_unit_and_columns():
    header = ["In ₹ crore", "FY 2026", "FY 2025"]
    rows = [["Revenues", "1,78,650", "1,62,990"],
            ["In US$ million", "FY 2026", "FY 2025"],
            ["Revenues", "20,158", "19,277"],
            ["Basic earnings per share (in ₹)", "0.81", "0.76"]]
    cells = extract_cells(header, rows, None)
    assert [(c.value, c.unit) for c in cells] == [
        ("1,78,650", "crore"), ("1,62,990", "crore"), ("20,158", "US$ million"),
        ("19,277", "US$ million"), ("0.81", "₹"), ("0.76", "₹")]
    assert {c.column for c in cells} == {"FY 2026", "FY 2025"}


def test_unit_column_and_footnote_marker():
    header = ["Parameter", "Unit", "Fiscal 2026"]
    cells = extract_cells(header, [["Total Scope 1", "tCO2e", "11,483 (3)"]], None)
    assert [(c.value, c.unit) for c in cells] == [("11,483", "tCO2e")]


def test_per_share_and_share_counts_do_not_inherit_crore():
    header = ["Particulars", "2026"]
    rows = [["Earnings per equity share", ""], ["Basic (in ₹ per share)", "71.58"],
            ["Diluted", "71.46"], ["Weighted average equity shares used", ""],
            ["Basic", "4,11,20,00,000"]]
    rows[0] = ["Earnings per equity share"] * 2
    rows[3] = ["Weighted average equity shares used"] * 2
    assert [c.unit for c in extract_cells(header, rows, "crore")] == ["₹", "₹", None]


def test_one_rupee_column_does_not_label_the_whole_table():
    header = ["Employee", "Experience (in years)", "Remuneration (In ₹) (1)", "No. of RSUs granted"]
    cells = extract_cells(header, [["Salil Parekh", "38", "82,59,82,399 (4)", "3,61,575"]], None)
    assert [c.unit for c in cells] == [None, "₹", None]


def test_dollar_column_beside_a_crore_column():
    header = ["Particulars", "in ₹ crore", "in US$"]
    cells = extract_cells(header, [["Fixed Board fee", "1.42", "150,000"]], "crore")
    assert [c.unit for c in cells] == ["crore", "US$"]


def test_percentage_columns_are_not_money():
    header = ["Name of entity", "Net assets as % age of consolidated", "Net assets Amount (In ₹ crore)"]
    cells = extract_cells(header, [["Panaya Ltd", "(0.12)", "(134)"]], "crore")
    assert [c.unit for c in cells] == ["%", "crore"]


def test_serial_numbered_rows_are_named_by_their_text():
    header = ["S.No", "State", "Aspirational district", "Amount spent (₹)"]
    cells = extract_cells(header, [["69", "Meghalaya", "Ri Bhoi", "1,31,465"]], None)
    assert [(c.row, c.column, c.value, c.unit) for c in cells] == [
        ("Meghalaya, Ri Bhoi", "Amount spent (₹)", "1,31,465", "₹")]


def test_two_label_columns_are_combined_and_spanned_labels_carry_down():
    header = ["", "", "Male Number"]
    rows = [["Board of Directors", "Board of Directors", "6"],
            ["Employees", "Junior", "51,073"], ["", "Middle", "1,08,289"]]
    assert [c.row for c in extract_cells(header, rows, None)] == [
        "Board of Directors", "Employees, Junior", "Employees, Middle"]


def test_unlabelled_total_is_named_a_subtotal():
    header = ["Particulars", "2026"]
    rows = [["Preference securities", "628"], ["Equity instruments", "2"], ["", "630"]]
    assert [c.row for c in extract_cells(header, rows, "crore")][-1] == "Subtotal"


def test_unlabelled_second_line_is_the_prior_year():
    header = ["Particulars", "Retail"]
    rows = [["Revenue", "23,077"], ["", "22,059"], ["Expenses", "11,529"], ["", "10,931"],
            ["Profit", "7,089"], ["", "7,133"]]
    assert [c.row for c in extract_cells(header, rows, "crore")][:4] == [
        "Revenue", "Revenue (prior year)", "Expenses", "Expenses (prior year)"]


def test_nested_headings_follow_their_typography():
    """Lower rank is a higher level: coloured before bold, then by indent."""
    header = ["Particulars", "2026"]
    rows = [["Non-current investments", ""], ["Quoted", ""], ["Government bonds", "24"],
            ["Unquoted", ""], ["Mutual funds", "9"],
            ["Current investments", ""], ["Quoted", ""], ["Government bonds", "100"]]
    top, sub, leaf = (0, 54), (1, 54), (2, 82)
    styles = [top, sub, leaf, sub, leaf, top, sub, leaf]
    cells = extract_cells(header, rows, "crore", styles)
    assert [(c.section, c.value) for c in cells] == [
        ("Non-current investments > Quoted", "24"),
        ("Non-current investments > Unquoted", "9"),
        ("Current investments > Quoted", "100")]
    chunk = table_chunks(header, rows, "Ctx", 200, words, styles)[0]
    assert "Current investments > Quoted" in chunk


def test_share_counts_are_not_money():
    header = ["Particulars", "Shares arising out of options", "Weighted average exercise price (₹)"]
    cells = extract_cells(header, [["Granted", "56,50,160", "1,580"]], "crore")
    assert [c.unit for c in cells] == [None, "₹"]


def test_an_empty_value_column_marks_the_table_unreliable():
    """Docling shifted the headers; the figures must not be used for calculations."""
    header = ["", "Male Number", "Male Median", "Female Number"]
    shifted = extract_cells(header, [["Junior", "51,073", "", "0.04"]], None)
    assert not any(c.reliable for c in shifted)
    aligned = extract_cells(header, [["Junior", "51,073", "0.04", "-"]], None)
    assert all(c.reliable for c in aligned)


def test_look_alike_rows_are_told_apart_by_their_text_columns():
    header = ["Statute", "Forum", "Period", "Amount ₹ crore"]
    rows = [["Finance Act", "High Court", "2008-09", "2"],
            ["Finance Act", "Appellate Tribunal", "2012-13", "267"],
            ["Customs Act", "Special Officer", "2008-09", "5"]]
    assert [c.row for c in extract_cells(header, rows, None)] == [
        "Finance Act, High Court, 2008-09", "Finance Act, Appellate Tribunal, 2012-13",
        "Customs Act"]


def test_totals_and_balances_do_not_inherit_a_heading():
    header = ["Particulars", "2026"]
    rows = [["Transferred from reserve", ""], ["Balance as at March 31", "96"],
            ["With treatment", ""], ["Total water discharged", "55"]]
    assert [c.section for c in extract_cells(header, rows, None)] == ["", ""]


def test_a_heading_indented_deeper_than_a_row_is_not_its_parent():
    header = ["Parameter", "2026"]
    rows = [["Discharge", ""], ["With treatment", ""], ["Others", "7"]]
    styles = [(1, 80), (2, 110), (2, 80)]
    assert [c.section for c in extract_cells(header, rows, None, styles)] == ["Discharge"]


@pytest.mark.parametrize("text, unit", [
    ("Total volume of water consumption (in kilolitres)", "kilolitres"),
    ("Energy consumed (In GJ)", "GJ"),
    ("Experience (in years)", None),
    ("In ₹ crore", "crore"),
])
def test_physical_units(text, unit):
    assert find_unit(text) == unit


def words(text):
    return len(text.split())


def test_long_table_repeats_header_and_section_in_every_chunk():
    header = ["Particulars", "2026"]
    rows = [["Assets", ""]] + [[f"Item {n}", f"{n},000"] for n in range(1, 30)]
    chunks = table_chunks(header, rows, "Consolidated | In ₹ crore", 40, words)
    assert len(chunks) > 1
    for chunk in chunks:
        assert words(chunk) <= 40
        assert chunk.startswith("Consolidated | In ₹ crore\nParticulars | 2026\nAssets")
    assert all(any(f"Item {n} | {n},000" in c for c in chunks) for n in range(1, 30))


def test_one_oversized_row_is_still_within_the_limit():
    chunks = table_chunks(["Label", "2026"], [["word " * 100, "5"]], "Ctx", 30, words)
    assert chunks and all(words(c) <= 30 for c in chunks)


def test_a_full_width_heading_survives_being_centred():
    header = ["Particulars", "Communication"]
    rows = [["Segmental revenues"] * 2, ["2026", "21,765"]]
    [figure] = extract_cells(header, rows, "crore", [(2, 200), (2, 60)])
    assert figure.section == "Segmental revenues"
