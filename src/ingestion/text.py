"""Text, number and unit normalisation for financial PDFs."""

import re
from decimal import Decimal

# Checked in order: the first matching pattern wins.
_UNITS = (
    (r"US\$\s*million", "US$ million"),
    (r"\bin\s+US\$", "US$"),
    (r"₹\s*crore", "crore"),
    (r"₹\s*million", "₹ million"),
    (r"\(\s*(?:in\s*)?₹\s*(?:per share\s*)?\)", "₹"),
    (r"\(\s*(?:in\s*)?%\s*\)|\bin\s*%|\bas\s+(?:a\s+)?%", "%"),
    (r"\bin\s+million\b", "million"),
    (r"\$\s*b(?:\.|n\b|illion\b)", "billion US$"),
    (r"\bin\s+USD\b", "US$"),
    (r"\(\s*in\s+kl\s*\)", "kilolitres"),
    (r"(?<!\d)(?<!\d )%|\b20\d\d %|\bpercentage of\b", "%"),  # "% held", but not "at least 2% of"
)
MONEY = ("crore", "US$ million", "₹ million")
CAPTION = re.compile(r"\(\s*in\b[^()]*\)", re.IGNORECASE)
_NUMBER = re.compile(r"-?\d+(?:,\d+)*(?:\.\d+)?")
_FOOTNOTE = re.compile(r"^(.*\d%?)\s*\(\d{1,2}\)$")


def clean(text: str) -> str:
    """Collapse whitespace and restore the rupee sign some fonts encode as a backtick."""
    return " ".join(text.replace("`", "₹").split())


def tidy(text: str) -> str:
    """Write the backup reader's text as the usual one does.

    It keeps printed dashes, so "\u20137.5" would not be read as a number, and leaves a space
    before some commas.
    """
    text = re.sub("[\u2010-\u2015\u2212]", "-", text)
    text = re.sub(r"^\s*-\s+(?=\d)", "-", text)
    return re.sub(r"(?<=\w)\s+,(?=\s)", ",", text)


_PHYSICAL = re.compile(
    r"\(\s*in\s+(kilolitres|metric tonnes|tonnes|MWh|MWp|GJ|tCO2e)\s*\)", re.IGNORECASE)


_SCALED = re.compile(r"\bin\s+(thousand|million|billion)s(\s+of\s+(?:USD|US\$|US dollars))?\b",
                     re.IGNORECASE)
_RATIO = re.compile(r"\(\s*(kilolitres|metric tonnes|tonnes|MWh|GJ|tCO2e)\s*/\s*(\w+)\s*\)", re.IGNORECASE)


def find_unit(text: str) -> str | None:
    if ratio := _RATIO.search(text):
        return f"{ratio[1]} / {ratio[2]}"
    if physical := _PHYSICAL.search(text):
        return physical[1]
    for pattern, unit in _UNITS:
        if re.search(pattern, text, re.IGNORECASE):
            return unit
    if scaled := _SCALED.search(text):
        return scaled[1].lower() + (" US$" if scaled[2] else "")
    return None


def caption_unit(text: str) -> str | None:
    """The unit of a line that says nothing else, e.g. "(In %)" printed above a table."""
    return find_unit(text) if CAPTION.fullmatch(text.strip()) else None


def strip_footnote(value: str) -> str:
    """`11,483 (3)` is the figure 11,483 with footnote 3."""
    match = _FOOTNOTE.match(value.strip())
    return match[1] if match else value.strip()


def parse_number(value: str) -> Decimal | None:
    """The number in a table cell, or None when the cell is not a single figure."""
    text = strip_footnote(value).replace("₹", "").strip().removesuffix("%").strip()
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1].strip()
    if not _NUMBER.fullmatch(text) or re.match(r"-?0\d", text):  # 060408 is a membership number
        return None
    number = Decimal(text.replace(",", ""))
    return -number if negative else number
