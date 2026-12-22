"""Find and mark the text on a page that an answer came from.

The model rewords what it reads, so exact search is not enough. Each sentence of
the answer is compared with the page sentence by sentence on shared words, with
rare words counting for more. When no single sentence covers it, the best partial
matches are marked. This shows what is related; it does not prove the answer.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass

import pymupdf

CLOSE = 0.5  # share of an answer sentence's (weighted) words found in the marked text
_MAX_PARTS = 3  # places marked per answer sentence
_MAX_WORDS = 60  # a longer run without a full stop is split at a line end
_COMMON = frozenset(
    "a an and are as at be been but by can could did do does for from had has have he her his how "
    "i if in into is it its more most not of on or our she should so some than that the their "
    "them then there these they this to was we were what when which who will with would you your "
    "also said says say stated noted according report about "
    "fiscal year crore".split())
_NUMBER = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")
_SENTENCE_END = re.compile(r"[.!?][\"'”’)\]]*$")
_NOT_AN_END = re.compile(r"^(?:[A-Z]\.|(?:[A-Za-z]\.){2,}|(?:Mr|Mrs|Ms|Dr|No|Inc|Ltd|vs|cf|al|e\.g|i\.e)\.)$")


@dataclass(frozen=True)
class Passage:
    text: str
    rects: list[pymupdf.Rect]  # one per printed line
    matched: list[pymupdf.Rect]  # the words shared with the answer
    share: float


@dataclass(frozen=True)
class Found:
    passages: list[Passage]
    figures: list[pymupdf.Rect]
    has_text: bool
    close: bool  # every answer sentence was largely found
    top: float | None  # how far down the visible page the first mark is, 0 to 1


def _stem(word: str) -> str:
    for ending in ("ization", "ations", "ation", "ments", "ment", "ously", "ous", "ings", "ing",
                   "ies", "ied", "ers", "er", "ed", "es", "ly", "s", "y", "e"):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[: -len(ending)]
    return word


def _terms(text: str) -> set[str]:
    """Content words as stems, and figures without their separators."""
    numbers = {n.replace(",", "") for n in _NUMBER.findall(text)}
    words = {_stem(w) for w in re.findall(r"[a-z]+", text.lower())
             if w not in _COMMON and len(w) > 1}
    return numbers | words


def _runs_on(line: list[tuple], word: tuple) -> bool:
    """Some PDFs store every line as its own block. A full line followed closely by
    another starting at the same margin is still the same paragraph."""
    height = word[3] - word[1]
    return (len(line) >= 4 and abs(line[0][0] - word[0]) < 3
            and 0 < word[1] - line[0][1] < 1.9 * height)


def _segments(words: list[tuple]) -> list[list[tuple]]:
    """Sentences of running text, and rows of tables, in reading order."""
    lines: dict[tuple, list[tuple]] = {}
    for word in words:
        lines.setdefault((word[5], word[6]), []).append(word)
    segments: list[list[tuple]] = [[]]
    for word in words:
        current = segments[-1]
        if current:
            last = current[-1]
            same_row = min(last[3], word[3]) - max(last[1], word[1]) > 0.5 * (word[3] - word[1])
            ended = _SENTENCE_END.search(last[4]) and not _NOT_AN_END.match(last[4])
            new_line = not same_row
            wide_gap = same_row and word[0] - last[2] > 3 * (word[3] - word[1])
            # A row of a table: its line ends, and its cells are far apart.
            was_row = any(b[0] - a[2] > 3 * (b[3] - b[1]) for a, b in zip(current, current[1:]))
            new_paragraph = new_line and word[5] != last[5] and not _runs_on(lines[last[5], last[6]], word)
            if ended or new_paragraph or (new_line and (was_row or len(current) >= _MAX_WORDS)) \
                    or (wide_gap and len(current) > 12):
                segments.append([])
        segments[-1].append(word)
    return [s for s in segments if s]


def _line_rects(words: list[tuple]) -> list[pymupdf.Rect]:
    rects: list[pymupdf.Rect] = []
    for word in words:
        box = pymupdf.Rect(word[:4])
        if rects and abs(rects[-1].y0 - box.y0) < 0.5 * box.height and box.x0 >= rects[-1].x0:
            rects[-1] |= box
        else:
            rects.append(box)
    return rects


def _join_rows(words: list[tuple]) -> list[tuple]:
    """Put cells printed on one line next to each other, wherever the PDF stored them.

    Only short pieces are moved, so the columns of running text stay apart.
    """
    lines: dict[tuple, list[tuple]] = {}
    for word in words:
        lines.setdefault((word[5], word[6]), []).append(word)
    rows: list[list[tuple]] = []
    for line in lines.values():
        middle = (line[0][1] + line[0][3]) / 2
        if len(line) <= 8:
            home = next((r for r in reversed(rows[-12:]) if len(r) <= 24
                         and r[0][1] < middle < r[0][3] and r[-1][2] <= line[0][0]
                         and any(ch.isdigit() for w in line for ch in w[4])), None)
            if home is not None:
                home.extend(line)
                continue
        rows.append(list(line))
    return [word for row in rows for word in row]


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[\d\W_]+", " ", text.lower()).split())


def _is_running_title(segment: list[tuple], neighbours: list[str]) -> bool:
    """A header or footer: short, and printed on the next or previous page too."""
    text = _plain(" ".join(w[4] for w in segment))
    return len(segment) <= 15 and len(text) > 8 and any(text in other for other in neighbours)


def find_evidence(page: pymupdf.Page, claims: list[str], figures: list[str]) -> Found:
    """`claims` are the answer's sentences; `figures` the numbers they cite, as printed.

    Positions are as the reader sees the page, also when it is stored sideways.
    """
    seen = [(*(pymupdf.Rect(w[:4]) * page.rotation_matrix).normalize(), *w[4:])
            for w in page.get_text("words")]
    words = _join_rows(seen)
    document = page.parent
    neighbours = [_plain(document[n].get_text()) for n in (page.number - 1, page.number + 1)
                  if 0 <= n < document.page_count] if document else []
    segments = [s for s in _segments(words) if not _is_running_title(s, neighbours)]
    terms = [_terms(" ".join(w[4] for w in segment)) for segment in segments]
    spread = Counter(term for found in terms for term in found)

    def weight(term: str) -> float:
        rarity = math.log(1 + len(segments) / (1 + spread[term]))
        return rarity * (1.5 if term[0].isdigit() else 1.0)

    chosen: dict[int, set[str]] = {}
    shares = []
    for claim in claims:
        wanted = _terms(claim)
        total = sum(map(weight, wanted))
        if not segments or not total:
            continue
        missing, picked = set(wanted), []
        for _ in range(_MAX_PARTS):
            scores = [sum(weight(t) for t in found & missing) for found in terms]
            best = max(range(len(segments)), key=scores.__getitem__)
            fresh = terms[best] & missing
            # Later places must add something of substance, not one stray word.
            if not fresh or (picked and (len(fresh) < 2 or scores[best] < 0.2 * total)):
                break
            picked.append(best)
            missing -= fresh
        share = 1 - sum(map(weight, missing)) / total
        numbers = {t for t in wanted if t[0].isdigit() and not re.fullmatch(r"20\d\d", t)}
        if numbers and not numbers & missing:  # every figure is in the marked text
            share = max(share, CLOSE)
        shares.append(share)
        for index in picked:
            chosen.setdefault(index, set()).update(wanted & terms[index])

    passages = []
    for index in sorted(chosen):
        segment = segments[index]
        shared = [pymupdf.Rect(w[:4]) for w in segment if _terms(w[4]) & chosen[index]]
        passages.append(Passage(" ".join(w[4] for w in segment), _line_rects(segment), shared,
                                len(chosen[index]) / max(1, len(terms[index]))))

    boxes = _figure_boxes(words, figures, passages)
    marks = [r for p in passages for r in p.rects] or boxes
    top = None
    if marks:
        top = max(0.0, min(1.0, min(r.y0 for r in marks) / page.rect.height))
    return Found(passages, boxes, bool(words), bool(shares) and min(shares) >= CLOSE, top)


def _figure_boxes(words: list[tuple], figures: list[str], passages: list[Passage]) -> list[pymupdf.Rect]:
    """The cited figures: those in or beside the marked text, else wherever they are printed."""
    boxes = []
    for figure in {f.replace(",", "") for f in figures if f.strip()}:
        hits = [pymupdf.Rect(w[:4]) for w in words
                if figure in {n.replace(",", "") for n in _NUMBER.findall(w[4])}]
        near = [h for h in hits if any(
            r.y0 - 1 <= (h.y0 + h.y1) / 2 <= r.y1 + 1 for p in passages for r in p.rects)]
        boxes += near or hits
    return boxes


def _is_dark(page: pymupdf.Page, rect: pymupdf.Rect) -> bool:
    """Whether the paper behind this text is dark. `rect` is as the reader sees it."""
    samples = page.get_pixmap(clip=rect, dpi=36, colorspace=pymupdf.csGRAY, annots=False).samples
    return bool(samples) and sorted(samples)[len(samples) // 2] < 120


def mark_page(page: pymupdf.Page, found: Found) -> None:
    """Mark the page object only; the file on disk is never saved.

    On white paper they are blended like a marker pen, so the text under them stays dark.
    That would vanish on a dark background, where a bright tint and outline are used.
    """
    back = page.derotation_matrix

    def pen(rect: pymupdf.Rect, colour: tuple, edge: tuple, width: float) -> None:
        area = rect + (-2, -1, 2, 1)
        if _is_dark(page, area):
            page.draw_rect((area * back).normalize(), color=colour, fill=colour,
                           fill_opacity=0.28, width=width + 0.8)
            return
        # Corner by corner, so the marker runs along the text on a sideways page.
        corners = [corner * back for corner in (area.tl, area.tr, area.bl, area.br)]
        page.add_highlight_annot(pymupdf.Quad(*corners)).set_colors(stroke=colour)
        page.draw_rect((area * back).normalize(), color=edge, width=width)

    for passage in found.passages:
        for rect in passage.rects:
            pen(rect, (1.0, 0.92, 0.50), (0.93, 0.72, 0.10), 0.4)
        for rect in passage.matched:
            page.draw_line(pymupdf.Point(rect.x0, rect.y1) * back,
                           pymupdf.Point(rect.x1, rect.y1) * back,
                           color=(0.10, 0.50, 0.68), width=1.1)
    for rect in found.figures:
        pen(rect, (0.55, 0.86, 0.97), (0.10, 0.50, 0.68), 1.0)
    for annotation in page.annots() or []:
        annotation.update()
