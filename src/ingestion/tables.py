"""Turn a table into figures that carry their context, and into searchable chunks.

`styles`, when given, has one `(level, indent)` pair per body row, or None. It
describes how the row label is printed; lower pairs are higher-level headings.
"""

import re
from dataclasses import dataclass

from src.ingestion.chunking import Counter, pack
from src.ingestion.text import MONEY, find_unit, parse_number, strip_footnote

Style = tuple[int, int] | None

_SERIAL = re.compile(r"(?:s|sl|sr)\.?\s*no\.?|#", re.IGNORECASE)
_MARKER = re.compile(r"\(\d{1,2}\)")  # a footnote number standing alone
# A total names itself; the heading printed above it may belong to an earlier group.
_OWN_HEADING = re.compile(r"(?:total\s+\w|balance as at)", re.IGNORECASE)
_COUNTS = ("shares used", "number of", "no. of", "(in shares)", "(in years)")


@dataclass(frozen=True)
class Cell:
    section: str
    row: str
    column: str
    value: str
    number: str
    unit: str | None
    reliable: bool = True


def is_section(row: list[str]) -> bool:
    """A row that only names a group: one label, or the label repeated across."""
    filled = {cell for cell in row if cell}
    return bool(row and row[0]) and filled == {row[0]}


def _is_header(row: list[str]) -> bool:
    """A second header inside the table, e.g. the same years in another currency."""
    rest = [cell for cell in row[1:] if cell]
    return bool(find_unit(row[0]) and rest and all(
        parse_number(c) is None and any(ch.isdigit() for ch in c) for c in rest))


def _label_width(header: list[str], rows: list[list[str]]) -> int:
    """How many leading columns name the row."""
    width = 1
    while width < len(header) - 1 and header[width] in ("", header[0]):
        column = [row[width] for row in rows]
        if any(parse_number(c) is not None and not _MARKER.fullmatch(c) for c in column):
            break
        if not any(ch.isalpha() for c in column for ch in c):
            break
        width += 1
    return width


def _row_labels(header: list[str], rows: list[list[str]]) -> tuple[list[str], set[int]]:
    """A name for every row, and the columns those names came from."""
    if header and _SERIAL.fullmatch(header[0].strip()):  # a serial number is not a name
        names = [i for i in range(1, len(header)) if any(
            any(ch.isalpha() for ch in row[i]) and parse_number(row[i]) is None for row in rows)]
        labels = [", ".join(row[i] for i in names
                            if any(ch.isalpha() for ch in row[i])) or row[0] for row in rows]
        return labels, {0, *names}

    width = _label_width(header, rows)
    labels, spanned = [], ""
    for row in rows:
        parts = list(dict.fromkeys(c for c in row[:width] if c))
        if row[0]:
            spanned = row[0]
        elif parts and spanned:
            parts.insert(0, spanned)
        labels.append(", ".join(parts))

    def has_values(index: int) -> bool:
        return any(parse_number(c) is not None for c in rows[index][width:])

    unnamed = [i for i in range(len(rows)) if not labels[i] and has_values(i)]
    named = [i for i in range(len(rows)) if labels[i] and has_values(i)]
    pairs = [i for i in unnamed if i - 1 in named]
    # Two-line records print last year's figures on an unlabelled second line.
    prior_year = len(pairs) >= 3 and len(pairs) >= 0.6 * len(named)
    for index in unnamed:
        if prior_year and index - 1 in named:
            labels[index] = f"{labels[index - 1]} (prior year)"
        elif any(i < index for i in named):
            labels[index] = "Subtotal"
    return _tell_apart(header, rows, labels, width), set(range(width))


def _tell_apart(header: list[str], rows: list[list[str]], labels: list[str],
                width: int) -> list[str]:
    """Extend names shared by several rows with what their other text columns say."""
    text_columns = []
    for i in range(width, len(header)):
        column = [row[i] for row in rows if not is_section(row)]
        if (header[i] and not header[i].lower().startswith(("note", "remark", "unit"))
                and any(any(ch.isalnum() for ch in c) for c in column)
                and all(parse_number(c) is None for c in column)):
            text_columns.append(i)
    seen = [label for label, row in zip(labels, rows) if label and not is_section(row)]
    repeated = {label for label in seen if seen.count(label) > 1}
    return [", ".join(dict.fromkeys([label, *(row[i] for i in text_columns if row[i])]))
            if label in repeated else label
            for label, row in zip(labels, rows)]


def _headings(rows: list[list[str]], styles: list[Style] | None) -> list[str]:
    """The heading path in force at each row, e.g. "Current investments > Quoted"."""
    stack: list[tuple[Style, str]] = []
    banners: set[str] = set()  # headings repeated across every column
    paths, had_data = [], False
    for index, row in enumerate(rows):
        if _is_header(row):
            stack = []
        elif is_section(row):
            style = styles[index] if styles else None
            if style is None or any(s is None for s, _ in stack):
                if had_data or style is None:
                    stack = []
            else:
                while had_data and stack and stack[-1][0] >= style:
                    stack.pop()
            if len(row) > 1 and all(row):
                banners.add(row[0])
            stack.append((style, row[0]))
            had_data = False
        else:
            had_data = True
            style = styles[index] if styles else None
            # A heading printed deeper than this row cannot be its parent.
            while (style and stack and stack[-1][0] and stack[-1][1] not in banners
                   and stack[-1][0] > style):
                stack.pop()
            if _OWN_HEADING.match(row[0]):
                stack = []
        paths.append(" > ".join(title for _, title in stack))
    return paths


def _table_unit(header: list[str], default: str | None) -> str | None:
    """A unit for the whole table: named beside the row labels, or one shared money unit.

    A rupee, percentage or dollar heading over a single column applies to that column only.
    """
    if unit := find_unit(header[0] if header else ""):
        return unit
    money = {u for u in map(find_unit, header[1:]) if u in MONEY}
    return money.pop() if len(money) == 1 else default


def _misaligned(header: list[str], rows: list[list[str]], labels: set[int]) -> bool:
    """A headed value column with nothing in it means figures sit under the wrong heading."""
    return any(
        header[i] and not header[i].lower().startswith(("note", "remark"))
        and not any(row[i] for row in rows if not is_section(row))
        for i in range(len(header)) if i not in labels)


def _unit(raw: str, label: str, column: str, section: str, declared: str | None,
          table_unit: str | None) -> str | None:
    """The most specific unit that applies to one figure."""
    if declared:
        return declared
    if raw.strip().endswith("%"):
        return "%"
    lowered = column.lower()
    if "shares" in lowered and "price" not in lowered and "₹" not in lowered:
        return None
    if unit := find_unit(label) or find_unit(column) or find_unit(section):
        return unit
    context = f"{section} {label} {column}".lower()
    if any(word in context for word in _COUNTS):
        return None
    if "per share" in context or "per equity share" in context:
        return "₹"
    return table_unit


def extract_cells(header: list[str], rows: list[list[str]], default_unit: str | None,
                  styles: list[Style] | None = None) -> list[Cell]:
    if not rows:
        return []
    cells: list[Cell] = []
    table_unit = _table_unit(header, default_unit)
    labels, label_columns = _row_labels(header, rows)
    reliable = not _misaligned(header, rows, label_columns)
    for row, label, section in zip(rows, labels, _headings(rows, styles)):
        if is_section(row):
            continue
        if _is_header(row):
            header, table_unit = row, find_unit(row[0])
            continue
        unit_column = next((i for i, h in enumerate(header) if h.strip().lower() == "unit"), None)
        for index, raw in enumerate(row):
            column = header[index] if index < len(header) else ""
            if index in label_columns or index == unit_column or column.lower().startswith("note"):
                continue
            number = parse_number(raw)
            if number is None:
                continue
            declared = row[unit_column] if unit_column is not None else None
            unit = _unit(raw, label, column, section, declared, table_unit)
            cells.append(Cell(section, label, column, strip_footnote(raw), str(number),
                              unit, reliable))
    return cells


def table_chunks(header: list[str], rows: list[list[str]], context: str, max_tokens: int,
                 count: Counter, styles: list[Style] | None = None) -> list[str]:
    """Split by rows, repeating the context, column header and headings in every chunk."""
    if not rows:
        return []
    head = f"{context}\n{' | '.join(header)}"
    if count(head) > max_tokens // 2:
        head = context
    labels, label_columns = _row_labels(header, rows)
    chunks: list[str] = []
    body: list[str] = []

    def flush() -> None:
        if body:
            chunks.append("\n".join([head, *body]))
            body.clear()

    for row, label, path in zip(rows, labels, _headings(rows, styles)):
        if is_section(row):
            line = path
        else:
            line = " | ".join([label, *(c for i, c in enumerate(row) if i not in label_columns)])
        if count("\n".join([head, *body, line])) <= max_tokens:
            body.append(line)
            continue
        flush()
        prefix = [path] if path and line != path else []
        if count("\n".join([head, *prefix, line])) <= max_tokens:
            body.extend([*prefix, line])
        else:
            chunks.extend(pack([line], head, max_tokens, count))
    flush()
    return chunks
