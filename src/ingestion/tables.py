"""Turn a table into figures that carry their context, and into searchable chunks."""

import re
from dataclasses import dataclass

from src.ingestion.chunking import Counter, pack
from src.ingestion.text import MONEY, find_unit, parse_number, strip_footnote


@dataclass(frozen=True)
class Cell:
    section: str
    row: str
    column: str
    value: str
    number: str
    unit: str | None


def is_section(row: list[str]) -> bool:
    """A row that only names a group: one label, or the label repeated across."""
    filled = {cell for cell in row if cell}
    return bool(row and row[0]) and filled == {row[0]}


def _is_header(row: list[str]) -> bool:
    """A second header inside the table, e.g. the same years in another currency."""
    rest = [cell for cell in row[1:] if cell]
    return bool(find_unit(row[0]) and rest and all(
        parse_number(c) is None and any(ch.isdigit() for ch in c) for c in rest))


_COUNTS = ("shares used", "number of", "no. of", "(in shares)", "(in years)")


def _table_unit(header: list[str], default: str | None) -> str | None:
    """A unit for the whole table: named beside the row labels, or one shared money unit.

    A rupee, percentage or dollar heading over a single column applies to that column only.
    """
    if unit := find_unit(header[0] if header else ""):
        return unit
    money = {u for u in map(find_unit, header[1:]) if u in MONEY}
    return money.pop() if len(money) == 1 else default


_SERIAL = re.compile(r"(?:s|sl|sr)\.?\s*no\.?|#", re.IGNORECASE)


def _row_label(header: list[str], row: list[str]) -> tuple[str, set[int]]:
    """The row's name and the columns it uses. A serial number is not a name."""
    if not (header and _SERIAL.fullmatch(header[0].strip())):
        return row[0], {0}
    names = {i: cell for i, cell in enumerate(row)
             if i and any(ch.isalpha() for ch in cell) and parse_number(cell) is None}
    return ", ".join(names.values()) or row[0], {0, *names}


def extract_cells(header: list[str], rows: list[list[str]], default_unit: str | None) -> list[Cell]:
    cells: list[Cell] = []
    section = ""
    table_unit = _table_unit(header, default_unit)
    for row in rows:
        if is_section(row):
            section = row[0]
            continue
        if _is_header(row):
            header, table_unit, section = row, find_unit(row[0]), ""
            continue
        unit_column = next((i for i, h in enumerate(header) if h.strip().lower() == "unit"), None)
        label, label_columns = _row_label(header, row)
        for index, raw in enumerate(row):
            if index in label_columns:
                continue
            column = header[index] if index < len(header) else ""
            if column.lower().startswith("note") or index == unit_column:
                continue
            number = parse_number(raw)
            if number is None:
                continue
            unit = ((row[unit_column] if unit_column is not None else None)
                    or ("%" if raw.strip().endswith("%") else None)
                    or find_unit(label) or find_unit(column) or find_unit(section))
            if not unit:
                context = f"{section} {label} {column}".lower()
                if any(word in context for word in _COUNTS):
                    unit = None
                elif "per share" in context or "per equity share" in context:
                    unit = "₹"
                else:
                    unit = table_unit
            cells.append(Cell(section, label, column, strip_footnote(raw), str(number), unit))
    return cells


def _line(row: list[str]) -> str:
    return row[0] if is_section(row) else " | ".join(row)


def table_chunks(header: list[str], rows: list[list[str]], context: str,
                 max_tokens: int, count: Counter) -> list[str]:
    """Split by rows, repeating the context, column header and section in every chunk."""
    head = f"{context}\n{' | '.join(header)}"
    if count(head) > max_tokens // 2:
        head = context
    chunks: list[str] = []
    section, body = "", []

    def flush() -> None:
        if body:
            chunks.append("\n".join([head, *body]))
            body.clear()

    for row in rows:
        line = _line(row)
        if is_section(row):
            section = line
        prefix = [section] if section and line != section else []
        if count("\n".join([head, *body, line])) <= max_tokens:
            body.append(line)
            continue
        flush()
        if count("\n".join([head, *prefix, line])) <= max_tokens:
            body.extend([*prefix, line])
        else:
            chunks.extend(pack([line], head, max_tokens, count))
    flush()
    return chunks
