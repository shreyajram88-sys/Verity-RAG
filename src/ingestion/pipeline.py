"""PDF to chunks and table figures, in resumable page batches.

Output, one folder per file content and pipeline version:
pages.jsonl, chunks.jsonl, cells.jsonl, figures.jsonl, figures/, batches/.
A chunk never spans two pages, so every citation names exactly one page.
"""

import hashlib
import json
import logging
import os
import re
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

import pymupdf

from src.config import get_settings
from src.ingestion.backup_torch import allow_plain_torchvision
from src.ingestion.chunking import pack
from src.ingestion.tables import (extract_cells, percentages_above, period_of, settle_header,
                                  table_chunks)
from src.ingestion.text import CAPTION, MONEY, caption_unit, clean, find_unit, respaced, tidy
from src.retriever.encoders import torch_blocked

log = logging.getLogger(__name__)

PIPELINE_VERSION = 11
MAX_TOKENS = 480  # the embedding model reads 512
MAX_BYTES = 100 * 1024 * 1024
MIN_COVERAGE = 0.6  # below this share of page words, keep the raw text layer too
_PRINTED = re.compile(r"Annual Report \d{4}-\d{2}\s+(\d+)")


class IngestError(ValueError):
    """The file cannot be ingested; the message is safe to show a user."""


@dataclass(frozen=True)
class IngestReport:
    folder: Path
    pages: int
    chunks: int
    cells: int
    failed_pages: list[int]


def _open(path: Path, max_pages: int) -> pymupdf.Document:
    if path.stat().st_size > MAX_BYTES:
        raise IngestError("file is larger than the size limit")
    with path.open("rb") as handle:
        if handle.read(5) != b"%PDF-":
            raise IngestError("not a PDF file")
    try:
        document = pymupdf.open(path)
    except Exception as error:
        raise IngestError("the PDF is corrupt") from error
    if document.needs_pass:
        raise IngestError("the PDF is encrypted")
    if not 0 < document.page_count <= max_pages:
        raise IngestError(f"the PDF must have between 1 and {max_pages} pages")
    return document


def _outline(document: pymupdf.Document) -> dict[int, tuple[str | None, str | None]]:
    """Page number to (section title, consolidated/standalone) from the bookmarks."""
    toc = document.get_toc()
    result = {}
    for number in range(1, document.page_count + 1):
        covering = [(level, clean(title)) for level, title, start in toc if start <= number]
        section = covering[-1][1] if covering else None
        basis = None
        for _, title in reversed(covering):
            lowered = title.lower()
            if "financial statements" in lowered:
                basis = next((b for b in ("standalone", "consolidated") if b in lowered), None)
                break
        result[number] = (section, basis)
    return result


def _page_info(page: pymupdf.Page) -> dict:
    text = clean(page.get_text())
    printed = _PRINTED.findall(text)
    return {
        "page": page.number + 1,
        "printed_page": int(printed[0]) if len(printed) == 1 else None,
        "text": text,
        "needs_ocr": len(text) < 50 and bool(page.get_images()),
        "empty": not text and not page.get_images() and not page.get_drawings(),
    }


def _page_unit(pdf: pymupdf.Document, index: int) -> str | None:
    """The page's money unit. A "(contd.)" page inherits it from where the table began."""
    while index >= 0:
        text = clean(pdf[index].get_text())
        found = [unit for unit in MONEY if unit == find_unit(text)]
        if found:
            return found[0]
        if "(contd" not in text.lower():
            return None
        index -= 1
    return None


# Column headings that show a financial statement: period columns, or the equity columns.
_PERIOD = re.compile(r"(?:year ended|as at) march 31|reserves and surplus", re.IGNORECASE)


def _run_on_unit(pdf: pymupdf.Document, index: int, header: list[str]) -> str | None:
    """A statement that runs on repeats its period columns but not always its unit."""
    period = _PERIOD.search(" ".join(header))
    if not period:
        return None
    for previous in range(index - 1, max(index - 7, -1), -1):
        text = clean(pdf[previous].get_text())
        if period[0].lower() not in text.lower():
            return None
        found = [unit for unit in MONEY if unit == find_unit(text)]
        if found:
            return found[0]
    return None


def _continued_unit(pdf: pymupdf.Document, index: int, header: list[str]) -> str | None:
    """The caption printed above a table that began on an earlier page, such as "(In %)"."""
    name = next((text for text in header[:3] if " " in text and len(text) > 8), None)
    if not name:
        return None
    for previous in range(index - 1, max(index - 11, -1), -1):
        text = clean(pdf[previous].get_text())
        at = text.rfind(name)
        if at < 0:
            return None
        captions = [m for m in CAPTION.finditer(text, 0, at) if find_unit(m[0])]
        if captions and at - captions[-1].end() < 60:
            return find_unit(captions[-1][0])
    return None


def printed_caption(page: pymupdf.Page, table: pymupdf.Rect) -> str | None:
    """The unit printed just above a table, such as "(In %)", which the reader can miss."""
    if page.rotation:
        return None  # table boxes and text lines use different coordinates
    found = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            left, top, right, bottom = line["bbox"]
            middle = (top + bottom) / 2
            if table.y0 - 24 < middle < table.y0 + 2 and table.x0 < (left + right) / 2 < table.x1 + 10:
                if unit := caption_unit(clean("".join(span["text"] for span in line["spans"]))):
                    found.append((middle, unit))
    return max(found)[1] if found else None


def introduced(sentence: str) -> bool:
    """Whether the text before a table announces it, so it is not the rest of an earlier one."""
    return sentence.rstrip().endswith(":")


def _page_title(page: pymupdf.Page) -> str | None:
    """The page's heading in display type, e.g. "Consolidated Balance Sheet"."""
    spans = [span for block in page.get_text("dict")["blocks"]
             for line in block.get("lines", []) for span in line["spans"]
             if any(ch.isalpha() for ch in span["text"])]
    if not spans:
        return None
    largest = max(span["size"] for span in spans)
    body = sorted(span["size"] for span in spans)[len(spans) // 2]
    if largest < 1.5 * body:
        return None
    return clean(" ".join(s["text"] for s in spans if s["size"] >= largest - 0.5))[:100]


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w{3,}", text.lower()))


@lru_cache(maxsize=1)
def _token_counter():
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(get_settings().embedding_model)
    return lambda text: len(tokenizer.encode(text, verbose=False))


def reader_blocked() -> bool:
    """Whether Windows refuses to load the usual PDF reader, as Smart App Control sometimes does.

    Asked again for every batch, so the usual reader is back as soon as it loads.
    """
    try:
        import docling_parse.pdf_parsers  # noqa: F401
    except ImportError as error:
        log.warning("using the backup PDF reader: %s", error)
        return True
    return False


def _tidy_document(document) -> None:
    for item, _ in document.iterate_items():
        if getattr(item, "text", None):
            item.text = tidy(item.text)
    for table in document.tables:
        for cell in table.data.table_cells:
            cell.text = tidy(cell.text)


@lru_cache(maxsize=4)
def _converter(ocr: bool, backup: bool):
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions(do_ocr=ocr, do_table_structure=True)
    choice = {}
    if backup:
        from src.ingestion.backup_reader import BackupReader

        choice["backend"] = BackupReader
    return DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options, **choice)})


def _row_styles(table, page: pymupdf.Page, rows: int) -> list[tuple[int, int] | None] | None:
    """How each row label is printed: (0 coloured, 1 bold, 2 plain) and its indent."""
    if page.rotation:
        return None  # cell boxes and text spans use different coordinates
    spans = [span for block in page.get_text("dict")["blocks"]
             for line in block.get("lines", []) for span in line["spans"]]
    styles = []
    for row in table.data.grid[-rows:]:
        box = row[0].bbox
        found = None
        if box:
            box = box.to_top_left_origin(page.rect.height)
            area = pymupdf.Rect(box.l, box.t, box.r, box.b)
            span = next((s for s in spans if pymupdf.Rect(s["bbox"]).intersects(area)), None)
            if span:
                channels = pymupdf.sRGB_to_rgb(span["color"])
                coloured = max(channels) - min(channels) > 60
                bold = "bold" in span["font"].lower()
                found = (0 if coloured else 1 if bold else 2, round(span["bbox"][0]))
        styles.append(found)
    return styles


def _grid(table) -> tuple[list[str], list[list[str]]]:
    """Column headers (joined across header rows) and body rows."""
    grid = table.data.grid
    # A title spread across the whole table may not be marked as part of the heading.
    titled = (len(grid) > 2 and len(grid[0]) > 2 and len({cell.text for cell in grid[0]}) == 1
              and not grid[0][0].column_header and any(cell.column_header for cell in grid[1]))
    head = 1 if titled else 0
    while head < len(grid) and any(cell.column_header for cell in grid[head]):
        head += 1
    head = head or 1
    header = [" ".join(dict.fromkeys(clean(row[i].text) for row in grid[:head])).strip()
              for i in range(len(grid[0]))] if grid else []
    return header, [[clean(cell.text) for cell in row] for row in grid[head:]]


def _items_by_page(document) -> dict[int, list]:
    pages: dict[int, list] = {}
    for item, _ in document.iterate_items():
        if item.prov:
            pages.setdefault(item.prov[0].page_no, []).append(item)
    return pages


def _build_page(info: dict, items: list, document, page: pymupdf.Page, context: tuple,
                document_id: str, folder: Path) -> dict:
    from docling_core.types.doc import DocItemLabel, PictureItem, TableItem

    section, basis = context
    number, count = info["page"], _token_counter()
    source = "ocr" if info["needs_ocr"] else "text_layer"
    title = _page_title(page)
    label = " | ".join(dict.fromkeys(filter(None, [basis and basis.title(), section, title])))
    page_unit = _page_unit(page.parent, page.number)
    chunks, cells, figures, warnings, texts, seen = [], [], [], [], [], []
    tables = 0
    nearest_unit = caption = None
    above = ""  # the sentence just before a table

    def add(kind: str, text: str, unit: str | None = None) -> None:
        chunks.append({
            "chunk_id": f"{document_id}-p{number:04}-{len(chunks):03}",
            "document_id": document_id, "page": number, "printed_page": info["printed_page"],
            "type": kind, "basis": basis, "section": section, "unit": unit,
            "source": source, "text": text,
        })

    def flush() -> None:
        if texts:
            for chunk in pack(texts, label or f"Page {number}", MAX_TOKENS, count):
                add("text", chunk)
            texts.clear()

    for item in items:
        if isinstance(item, TableItem):
            header, rows = _grid(item)
            if not rows:
                continue
            flush()
            styles = _row_styles(item, page, len(rows))
            header, rows, styles, table_unit = settle_header(header, rows, styles)
            period = period_of(above, header, rows)
            unit = find_unit(" ".join(header))
            box = item.prov[0].bbox.to_top_left_origin(page.rect.height)
            above_table = printed_caption(page, pymupdf.Rect(box.l, box.t, box.r, box.b))
            continues = not tables and not introduced(above)
            unit = (table_unit or (unit if unit in MONEY else None) or caption or above_table
                    or percentages_above(above, header, rows) or nearest_unit
                    or (_continued_unit(page.parent, page.number, header) if continues else None)
                    or page_unit
                    or (None if introduced(above)
                        else _run_on_unit(page.parent, page.number, header)))
            tables, caption, above = tables + 1, None, ""
            table_id = f"p{number}-t{len(seen) + 1}"
            seen.append(" ".join(header + [value for row in rows for value in row]))
            # A list of contents gives page numbers, not figures.
            listed = item.label == DocItemLabel.DOCUMENT_INDEX
            for cell in () if listed else extract_cells(header, rows, unit, styles, period):
                record = asdict(cell) | {
                    "document_id": document_id, "page": number, "table_id": table_id,
                    "printed_page": info["printed_page"], "basis": basis}
                record["verified"] = source == "text_layer" and cell.value in info["text"]
                cells.append(record)
            heading = " | ".join(filter(None, [label, unit and f"In {unit}"]))
            for chunk in table_chunks(header, rows, heading or f"Page {number}",
                                      MAX_TOKENS, count, styles, period):
                add("table", chunk, unit)
        elif isinstance(item, PictureItem):
            box = item.prov[0].bbox.to_top_left_origin(page.rect.height)
            area = pymupdf.Rect(box.l, box.t, box.r, box.b) & page.rect
            if area.get_area() < 0.03 * page.rect.get_area():
                continue
            name = f"p{number:04}-{len(figures) + 1}.png"
            (folder / "figures").mkdir(exist_ok=True)
            page.get_pixmap(clip=area, dpi=110).save(folder / "figures" / name)
            caption = clean(item.caption_text(document))
            figures.append({"document_id": document_id, "page": number, "file": name,
                            "caption": caption, "interpreted": False})
        else:
            text = clean(getattr(item, "text", ""))
            if not text or str(item.label) in ("page_header", "page_footer"):
                continue
            found = find_unit(text)
            nearest_unit = found if found in MONEY else nearest_unit
            if alone := caption_unit(text):
                caption = alone
            else:
                caption, above = None, text
            seen.append(text)
            texts.append(text)
    flush()

    expected = _words(info["text"])
    if expected and len(expected & _words(" ".join(seen))) / len(expected) < MIN_COVERAGE:
        warnings.append("layout_fallback")
        for chunk in pack([info["text"]], label or f"Page {number}", MAX_TOKENS, count):
            add("text", chunk)
    if any(not c["verified"] for c in cells) and source == "text_layer":
        warnings.append("table_value_not_in_text_layer")

    status = "ocr" if info["needs_ocr"] else "ok"
    if not chunks:
        status = "empty"
    return {"pages": [{"page": number, "printed_page": info["printed_page"], "basis": basis,
                       "status": status, "warnings": warnings}],
            "chunks": chunks, "cells": cells, "figures": figures}


def _failed_page(number: int, error: Exception) -> dict:
    return {"pages": [{"page": number, "status": "failed", "warnings": [type(error).__name__]}],
            "chunks": [], "cells": [], "figures": []}


def _runs(infos: list[dict]) -> list[list[dict]]:
    """Consecutive pages that need the same OCR setting."""
    runs: list[list[dict]] = []
    for info in infos:
        if runs and runs[-1][0]["needs_ocr"] == info["needs_ocr"]:
            runs[-1].append(info)
        else:
            runs.append([info])
    return runs


def _process(path: Path, pdf, infos: list[dict], outline: dict, document_id: str,
             folder: Path) -> list[dict]:
    first, last = infos[0]["page"], infos[-1]["page"]
    try:
        backup = reader_blocked()
        document = _converter(infos[0]["needs_ocr"], backup).convert(
            path, page_range=(first, last)).document
        if backup:
            _tidy_document(document)
        items = _items_by_page(document)
        for info in infos if backup else ():
            for item in items.get(info["page"], []):
                if getattr(item, "text", None):
                    item.text = respaced(item.text, tidy(info["text"]))
        results = [_build_page(info, items.get(info["page"], []), document, pdf[info["page"] - 1],
                               outline[info["page"]], document_id, folder) for info in infos]
        if backup:
            for result in results:
                result["pages"][0]["warnings"].append("backup_reader")
        return results
    except Exception as error:  # one bad page must not lose the others
        log.warning("pages %s-%s failed: %s", first, last, error)
        if len(infos) == 1:
            return [_failed_page(first, error)]
        return [result for info in infos
                for result in _process(path, pdf, [info], outline, document_id, folder)]


def _write(path: Path, content: str) -> None:
    """Replace a file in one step, so an interrupted run leaves no partial output."""
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    os.replace(temporary, path)


def ingest(path: Path, out_root: Path, batch_size: int = 10, max_pages: int = 1000,
           progress=None) -> IngestReport:
    path = Path(path)
    pdf = _open(path, max_pages)
    if torch_blocked():  # every page would fail, after a long wait each
        pdf.close()
        raise IngestError("Windows is blocking a file Verity needs to read new PDFs. Please "
                          "restart Verity later and add this PDF again")
    allow_plain_torchvision()
    document_id = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    folder = Path(out_root) / f"{document_id}-v{PIPELINE_VERSION}"
    (folder / "batches").mkdir(parents=True, exist_ok=True)
    outline = _outline(pdf)
    merged: dict[str, list] = {"pages": [], "chunks": [], "cells": [], "figures": []}

    for start in range(1, pdf.page_count + 1, batch_size):
        end = min(start + batch_size - 1, pdf.page_count)
        cache = folder / "batches" / f"{start:04}-{end:04}.json"
        batch = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else None
        if batch is None or any(p["status"] == "failed" for p in batch["pages"]):
            infos = [_page_info(pdf[n - 1]) for n in range(start, end + 1)]
            batch = {key: [] for key in merged}
            for run in _runs(infos):
                if all(info["empty"] for info in run):
                    results = [{"pages": [{"page": i["page"], "status": "empty", "warnings": []}],
                                "chunks": [], "cells": [], "figures": []} for i in run]
                else:
                    results = _process(path, pdf, run, outline, document_id, folder)
                for result in results:
                    for key in merged:
                        batch[key].extend(result[key])
            _write(cache, json.dumps(batch, ensure_ascii=False))
        for key in merged:
            merged[key].extend(batch[key])
        if progress:
            progress(end, pdf.page_count)

    for key, records in merged.items():
        _write(folder / f"{key}.jsonl",
               "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))
    failed = [p["page"] for p in merged["pages"] if p["status"] == "failed"]
    report = IngestReport(folder, pdf.page_count, len(merged["chunks"]), len(merged["cells"]), failed)
    pdf.close()
    return report


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.WARNING)
    print(ingest(Path(sys.argv[1]), get_settings().processed_dir,
                 progress=lambda done, total: print(f"pages {done}/{total}", flush=True)))
