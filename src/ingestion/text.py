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
)
MONEY = ("crore", "US$ million", "₹ million")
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


def find_unit(text: str) -> str | None:
    if physical := _PHYSICAL.search(text):
        return physical[1]
    for pattern, unit in _UNITS:
        if re.search(pattern, text, re.IGNORECASE):
            return unit
    return None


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
    if not _NUMBER.fullmatch(text):
        return None
    number = Decimal(text.replace(",", ""))
    return -number if negative else number
