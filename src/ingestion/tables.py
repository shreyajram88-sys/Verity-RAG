"""Turn a table into figures that carry their context, and into searchable chunks.

`styles`, when given, has one `(level, indent)` pair per body row, or None. It
describes how the row label is printed; lower pairs are higher-level headings.
"""

import re
from dataclasses import dataclass
from os.path import commonprefix

from src.ingestion.chunking import Counter, pack
from src.ingestion.text import MONEY, caption_unit, find_unit, parse_number, strip_footnote

Style = tuple[int, int] | None

_SERIAL = re.compile(r"(?:s|sl|sr)\.?\s*no\.?|#", re.IGNORECASE)
_MARKER = re.compile(r"\(\d{1,2}\)")  # a footnote number standing alone
# A total names itself; the heading printed above it may belong to an earlier group.
_OWN_HEADING = re.compile(r"(?:total\s+\w|balance as at)", re.IGNORECASE)
_COUNTS = ("shares used", "equivalent shares", "number of", "no. of", "(in shares)", "(in years)", "contractual life")
_COUNT_COLUMN = re.compile(r"\b(?:number|no\.|total(?=\s*\())(?:\s*\([A-Z]\))?$", re.IGNORECASE)
_CODE_COLUMN = re.compile(r"\bpin code\b|identification number|membership no|registration number",
                          re.IGNORECASE)
_NOTHING = ("na", "n/a", "nil")

_MONTH = ("(January|February|March|April|May|June|July|August|September|October|November|December)")
_LEADING_CAPTION = re.compile(r"^(\(\s*in\b[^()]*\))\s*(?=\S)", re.IGNORECASE)
_BROKEN_CAPTION = re.compile(
    r"^(?:\(In(?: ₹(?: crore)?)?|(?:₹ )?crore\))\s+(?=(?:As at|Year ended)\b)", re.IGNORECASE)
_DATE_START = re.compile(rf"^(.*?)\b{_MONTH} (20\d\d)$")
_DATE_END = re.compile(r"^(.*?)\b(\d{1,2}), (20\d\d)$")
_OPENING = re.compile(r"^(.*\S)\s+(\(\d[\d,.]{2,}\)|\d[\d,]*(?:\.\d+)?)$")
_PAIR = re.compile(r"(\(?-?\d[\d,.]*%?\)?|-) (\((?!\d{1,2}\)$)-?\d[\d,.]*%?\)|-?\d[\d,.]*%?|-)")
_SPACED = re.compile(r"\d{1,3}(?: \d{3})+")  # 2 887
# Printed under a row to describe it: "[Amount paid ...]", "10,000 (10,000) shares ₹10 per share".
_REMARK = re.compile(r"\[.*\]|(?:nil|[\d,]+)\s*\(\s*(?:nil|[\d,]+)\s*\)[\w\s]{0,30}\b(?:share|stock).*",
                     re.IGNORECASE)
_DATED = re.compile(r"^(.*?)\s*\b((?:As at|Year ended)\b.*)$", re.IGNORECASE)
_RUN_OVER = re.compile(r"([^()\d]*\)) (\S+)")
_ONE_YEAR = re.compile(r"20\d\d")
_PERIOD = re.compile(rf"\b(as at|as of|year ended|quarter ended)\s+{_MONTH} (\d{{1,2}}), (20\d\d)",
                     re.IGNORECASE)


@dataclass(frozen=True)
class Cell:
    section: str
    row: str
    column: str
    value: str
    number: str
    unit: str | None
    reliable: bool = True


def _settle_captions(header: list[str]) -> tuple[list[str], str | None]:
    """Take "(In ₹ crore)" printed above the last column as the unit of the whole table."""
    if len(header) > 2 and header[-2].startswith("(In ") and header[-1].startswith("%) "):
        return [*header[:-2], header[-2][4:], header[-1][3:]], "%"
    found = {}
    for i, text in enumerate(header[1:], 1):
        if match := _LEADING_CAPTION.match(text):
            unit, rest = caption_unit(match[1]), text[match.end():]
            # "(In %) Change" is about that column; "(In %) March 31, 2025" is about them all.
            if unit and (unit in MONEY or _ONE_YEAR.search(rest)):
                found[i] = (unit, rest)
    if len({unit for unit, _ in found.values()}) != 1:
        return header, None
    header = [found[i][1] if i in found else text for i, text in enumerate(header)]
    return header, next(iter(found.values()))[0]


def _settle_dates(header: list[str]) -> list[str]:
    """Mend "As at March 2026" beside "31, 2025": one date line cut between two columns."""
    if any(text.startswith("crore) ") for text in header):
        header = [text.removeprefix("(In ₹ ") for text in header]
    header = [_BROKEN_CAPTION.sub("", text) for text in header]
    for i in range(1, len(header) - 1):
        start, end = _DATE_START.match(header[i]), _DATE_END.match(header[i + 1])
        if start and end and not re.search(_MONTH, header[i + 1]):
            lead, month, year = start.groups()
            header[i] = f"{lead}{month} {end[2]}, {year}"
            header[i + 1] = f"{end[1] or lead}{month} {end[2]}, {end[3]}"
    return header


def _settle_groups(header: list[str]) -> list[str]:
    """Give "Pension" to both years below it, where the reader gave it to the first alone."""
    if len(header) % 2 == 0 or len(header) < 5:
        return header
    header = list(header)
    for i in range(2, len(header), 2):
        first, second = _DATED.match(header[i - 1]), _DATED.match(header[i])
        if first and second and first[1] and not second[1] and first[2] != second[2]:
            header[i] = f"{first[1]} {second[2]}"
    return header


def _split_names(header: list[str], at: int) -> list[str] | None:
    """The heading for two columns read as one, if the words to name both are there."""
    if years := re.fullmatch(r"(.*\b)(20\d\d) (20\d\d)", header[at]):
        return [*header[:at], years[1] + years[2], years[1] + years[3], *header[at + 1:]]
    if at < 3:
        return None
    # "Asset Land", "Asset Buildings Computers", "Total": the second name slid to the left.
    left, before = header[at - 1].split(), header[at - 2].split()
    shared = len(commonprefix([left, before]))
    if not shared or len(left) != shared + 2:
        return None
    return [*header[:at - 1], " ".join(left[:-1]), " ".join([*left[:shared], left[-1]]), *header[at:]]


def _split_columns(header: list[str], rows: list[list[str]]) -> tuple[list[str], list[list[str]]]:
    """Undo two columns read as one, where every row holds two figures, as in "353 783"."""
    for at in range(len(header) - 1, 0, -1):
        filled = [row[at] for row in rows if row[at]]
        pairs = [_PAIR.fullmatch(cell) for cell in filled]
        if len(filled) < 2 or not all(pairs) or all(map(_SPACED.fullmatch, filled)):
            continue
        if names := _split_names(header, at):
            header = names
            rows = [[*row[:at], *(_PAIR.fullmatch(row[at]).groups() if row[at] else ("", "")),
                     *row[at + 1:]] for row in rows]
    return header, rows


def settle_header(header: list[str], rows: list[list[str]], styles: list[Style] | None
                  ) -> tuple[list[str], list[list[str]], list[Style] | None, str | None]:
    """Put right what the table reader mixes up: captions, cut dates, an opening balance read
    as part of the heading, and row names broken inside brackets. Also the table's unit."""
    header, rows = _split_columns(header, rows)
    header, unit = _settle_captions(header)
    header = _settle_groups(_settle_dates(header))
    rows, styles = [list(row) for row in rows], list(styles) if styles else None

    for i, text in enumerate(header):  # the end of a heading read into the first row
        over = _RUN_OVER.fullmatch(rows[0][i]) if rows and text.count("(") > text.count(")") else None
        if over and parse_number(over[2]) is not None:
            header[i], rows[0][i] = f"{text} {over[1]}", over[2]

    opening = [_OPENING.match(text) for text in header[1:]]
    name = re.match(r"Particulars\s+(\S.*)", header[0]) if header else None
    if name and sum(map(bool, opening)) >= max(3, len(opening) / 2):
        rows.insert(0, [name[1], *(m[2] if m else "" for m in opening)])
        header = ["Particulars", *(m[1] if m else text for m, text in zip(opening, header[1:]))]
        if styles is not None:
            styles.insert(0, None)

    index = 0
    while index < len(rows) - 1:
        first, second = rows[index][0], rows[index + 1][0]
        broken = first.count("(") > first.count(")") and second.count(")") > second.count("(")
        runs_on = len(first) > 20 and re.match(r"\((?![ivx]+\)|[a-z]\))[a-z]", second) and any(rows[index + 1][1:])
        if ((broken or runs_on) and not _REMARK.fullmatch(first)
                and all(parse_number(cell) is None for cell in rows[index][1:])):
            rows[index + 1][0] = f"{first} {second}"
            del rows[index]
            if styles is not None:
                del styles[index + 1]
        index += 1
    return header, rows, styles, unit


def period_of(caption: str, header: list[str], rows: list[list[str]]) -> str | None:
    """The one date the sentence above gives, when the table itself does not say when."""
    if any(_ONE_YEAR.search(text) for text in header) or any(
            re.fullmatch(r"(?:fiscal )?20\d\d", row[0], re.IGNORECASE) for row in rows):
        return None
    if len(set(_ONE_YEAR.findall(caption))) != 1 or not (found := _PERIOD.search(caption)):
        return None
    kind, month, day, year = found.groups()
    return f"{kind.capitalize()} {month} {day}, {year}"


def percentages_above(sentence: str, header: list[str], rows: list[list[str]]) -> str | None:
    """"%" when the sentence above says so and the columns are only years or dates."""
    if not re.search(r"^\W*(?:\w{1,3}\W\s*)?(?:percentage|%) of\b|\bas (?:a )?% of\b", sentence,
                     re.IGNORECASE):
        return None
    numbers = [n for row in rows for n in map(parse_number, row[1:]) if n is not None]
    dated = all(_ONE_YEAR.search(text) and not find_unit(text) for text in header[1:])
    return "%" if numbers and dated and all(abs(n) <= 100 for n in numbers) else None


def is_section(row: list[str]) -> bool:
    """A row that only names a group: one label, or the label repeated across."""
    filled = {cell for cell in row if cell}
    return bool(row and row[0]) and filled == {row[0]}


def _is_remark(row: list[str]) -> bool:
    return is_section(row) and bool(_REMARK.fullmatch(row[0]))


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
        def says(cell: str) -> bool:
            return any(ch.isalpha() for ch in cell) and cell.lower() not in _NOTHING

        names = [i for i in range(1, len(header)) if any(
            says(row[i]) and parse_number(row[i]) is None for row in rows)]
        if not names and len(header) > 1 and all(_ONE_YEAR.fullmatch(row[1]) for row in rows):
            return [row[1] for row in rows], {0, 1}
        labels = [", ".join(row[i] for i in names if says(row[i])) or row[0] for row in rows]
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
    indented = False  # whether the last heading has had a row further in than itself
    paths, had_data = [], False
    for index, row in enumerate(rows):
        if _is_header(row):
            stack = []
        elif _is_remark(row):
            pass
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
            had_data = indented = False
        else:
            had_data = True
            style = styles[index] if styles else None
            # A heading printed deeper than this row cannot be its parent.
            while (style and stack and stack[-1][0] and stack[-1][1] not in banners
                   and stack[-1][0] > style):
                stack.pop()
            if style and stack and stack[-1][0] and stack[-1][1] not in banners:
                (level, indent), (own_level, own_indent) = stack[-1][0], style
                if indented and level == own_level and own_indent <= indent:
                    stack.pop()  # back at the heading's own indent: its group has ended
                    indented = False
                else:
                    indented = indented or own_indent > indent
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
    lowered, column_unit = column.lower(), find_unit(column)
    if _COUNT_COLUMN.search(column) or "contractual life" in lowered:
        return None
    if column_unit == "%":
        return "%"
    if "$ ads" in label.lower() and re.search(r"\bAD[SR]\b", column):
        return "US$"
    if "per rupee" in label.lower():  # an intensity: the volume's unit for each rupee earned
        unit = find_unit(label) or column_unit or find_unit(section)
        return f"{unit} per rupee" if unit and unit not in (*MONEY, "%", "₹") else None
    if find_unit(label) != "₹" and "shares" in lowered and "price" not in lowered and "₹" not in lowered:
        return None
    if unit := find_unit(label) or column_unit or find_unit(section):
        return unit
    context = f"{section} {label} {column}".lower()
    if any(word in context for word in _COUNTS):
        return None
    if "share price" in context or "per share" in context or "per equity share" in context:
        return "₹"
    return table_unit


def extract_cells(header: list[str], rows: list[list[str]], default_unit: str | None,
                  styles: list[Style] | None = None, period: str | None = None) -> list[Cell]:
    if not rows:
        return []
    cells: list[Cell] = []
    table_unit = _table_unit(header, default_unit)
    labels, label_columns = _row_labels(header, rows)
    reliable = not _misaligned(header, rows, label_columns)
    spaced = not any(re.search(r"\d,\d{3}", cell) for row in rows for cell in row[1:])
    for row, label, section in zip(rows, labels, _headings(rows, styles)):
        if is_section(row):
            continue
        if _is_header(row):
            header, table_unit = row, find_unit(row[0])
            continue
        unit_column = next((i for i, h in enumerate(header)
                            if h.strip().lower() in ("unit", "please specify unit")), None)
        section = " > ".join(filter(None, [period, section]))
        for index, raw in enumerate(row):
            column = header[index] if index < len(header) else ""
            if index in label_columns or index == unit_column or column.lower().startswith("note")\
                    or _CODE_COLUMN.search(column):
                continue
            joined = spaced and _SPACED.fullmatch(raw)
            number = parse_number(raw.replace(" ", "") if joined else raw)
            if number is None or (column.lower() == "year" and _ONE_YEAR.fullmatch(raw)):
                continue
            declared = row[unit_column] if unit_column is not None else None
            unit = _unit(raw, label, column, section, declared, table_unit)
            cells.append(Cell(section, label, column, strip_footnote(raw), str(number),
                              unit, reliable))
    return cells


def table_chunks(header: list[str], rows: list[list[str]], context: str, max_tokens: int,
                 count: Counter, styles: list[Style] | None = None,
                 period: str | None = None) -> list[str]:
    """Split by rows, repeating the context, column header and headings in every chunk."""
    if not rows:
        return []
    context = "\n".join(filter(None, [context, period]))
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
            line = row[0] if _is_remark(row) else path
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
