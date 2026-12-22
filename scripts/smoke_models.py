"""Download the local models and run each once on the GPU.

Run:  .\\.venv\\Scripts\\python.exe -m scripts.smoke_models
"""

import tempfile
from pathlib import Path

import httpx
import pymupdf

from src.config import get_settings

ROWS = [("Particulars", "2026", "2025"), ("Revenue", "1,62,990", "1,53,670"),
        ("Net profit", "26,750", "26,248")]


def build_pdf(path: Path) -> None:
    """Page 1: a ruled table with a text layer. Page 2: the same words as a picture."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((60, 60), "Consolidated results (in crore)", fontsize=14)
    for r, row in enumerate(ROWS):
        for c, value in enumerate(row):
            cell = pymupdf.Rect(60 + c * 150, 80 + r * 24, 210 + c * 150, 104 + r * 24)
            page.draw_rect(cell)
            page.insert_text((cell.x0 + 6, cell.y1 - 8), value, fontsize=11)
    scan = doc.new_page()
    source = pymupdf.open()
    source.new_page().insert_text((60, 100), "Scanned dividend statement", fontsize=28)
    scan.insert_image(scan.rect, pixmap=source[0].get_pixmap(dpi=150))
    doc.save(path)


def check_docling() -> None:
    from docling.document_converter import DocumentConverter

    with tempfile.TemporaryDirectory() as folder:
        pdf = Path(folder) / "smoke.pdf"
        build_pdf(pdf)
        document = DocumentConverter().convert(pdf).document
        text = document.export_to_markdown()
    assert document.tables, "Docling found no table"
    assert "1,62,990" in text, f"table value missing:\n{text}"
    assert "dividend" in text.lower(), f"OCR text missing:\n{text}"
    print("ok    Docling layout, table structure and OCR")


def check_retrieval_models(settings) -> None:
    import torch
    from fastembed import SparseTextEmbedding
    from sentence_transformers import CrossEncoder, SentenceTransformer

    device = "cuda" if torch.cuda.is_available() else "cpu"
    vector = SentenceTransformer(settings.embedding_model, device=device).encode("revenue")
    print(f"ok    embeddings, {len(vector)} dimensions on {device}")
    scores = CrossEncoder(settings.reranker_model, device=device).predict(
        [("What was revenue?", "Revenue was 1,62,990 crore."),
         ("What was revenue?", "The board met in April.")])
    assert scores[0] > scores[1], "reranker ordering is wrong"
    print(f"ok    reranker on {device}")
    sparse = next(SparseTextEmbedding("Qdrant/bm25", cache_dir=str(settings.data_dir / "models")).embed(["revenue 1,62,990"]))
    print(f"ok    BM25 encoder, {len(sparse.indices)} terms")


def check_ollama(settings) -> None:
    response = httpx.post(
        f"{settings.ollama_url}/api/generate",
        json={"model": settings.llm_model, "prompt": "Reply with the word ready.",
              "stream": False, "think": False,
              "options": {"num_ctx": settings.llm_num_ctx, "temperature": 0}},
        timeout=300,
    )
    response.raise_for_status()
    print(f"ok    Ollama {settings.llm_model}: {response.json()['response'].strip()!r}")


if __name__ == "__main__":
    configuration = get_settings()
    check_docling()
    check_retrieval_models(configuration)
    check_ollama(configuration)
