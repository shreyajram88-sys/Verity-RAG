"""Compare search modes on the golden set, scored on pages.

Run:  .\\.venv\\Scripts\\python.exe -m scripts.eval_retrieval [question_file]
`question_file` is a name in evaluation/, golden_set.jsonl by default.
"""

import json
import statistics
import sys
import time
from datetime import datetime
from decimal import Decimal

import pymupdf

from src.config import PROJECT_ROOT, get_settings
from src.eval.metrics import (grouped_recall_at_k, ndcg_at_k, numbers_in, recall_at_k,
                              reciprocal_rank)
from src.retriever.index import open_index

MODES = ("dense", "sparse", "hybrid", "rerank")
DEPTH = 50  # chunks retrieved before they are collapsed into pages


def fact_pages(item: dict, pages: list[set]) -> list[set[int]]:
    """For each evidence, the labelled page plus any page printing the same large figures.

    Only figures of 1,000 or more count: they are distinctive enough to be the same fact.
    The rule is applied to every question, whatever the search returned.
    """
    wanted = set()
    for value in item.get("values", []):
        parts = value.get("derivation", value["value"]).split()
        wanted |= {Decimal(p.replace(",", "")) for p in parts if p[0].isdigit()}
    wanted = {n for n in wanted if n >= 1000}
    groups = []
    for evidence in item["evidence"]:
        figures = wanted & numbers_in(evidence["quote"])
        same = {n for n, found in enumerate(pages, 1) if figures and figures <= found}
        groups.append({evidence["page"], *same})
    return groups


def main() -> None:
    golden = PROJECT_ROOT / "evaluation" / (sys.argv[1] if sys.argv[1:] else "golden_set.jsonl")
    items = [json.loads(line) for line in golden.read_text(encoding="utf-8").splitlines()]
    items = [item for item in items if item["answerable"]]
    report_pdf = get_settings().sample_documents_dir / "infosys_annual_report.pdf"
    with pymupdf.open(report_pdf) as document:
        printed = [numbers_in(page.get_text()) for page in document]
    index = open_index()
    index.search("warm up")

    report = {"run": datetime.now().isoformat(timespec="seconds"), "questions": len(items),
              "modes": {}}
    for mode in MODES:
        rows = []
        for item in items:
            start = time.perf_counter()
            hits = index.search(item["question"], mode=mode, limit=DEPTH, candidates=DEPTH)
            elapsed = time.perf_counter() - start
            ranked = [h.page for h in hits]
            relevant = {e["page"] for e in item["evidence"]}
            rows.append({
                "id": item["id"], "category": item["category"],
                "recall@5": recall_at_k(ranked, relevant, 5),
                "recall@10": recall_at_k(ranked, relevant, 10),
                "same_figure_recall@10": grouped_recall_at_k(
                    ranked, fact_pages(item, printed), 10),
                "mrr": reciprocal_rank(ranked, relevant),
                "ndcg@10": ndcg_at_k(ranked, relevant, 10),
                "seconds": elapsed,
                "top_pages": list(dict.fromkeys(ranked))[:10],
                "expected": sorted(relevant)})
        summary = {key: round(statistics.mean(r[key] for r in rows), 3)
                   for key in ("recall@5", "recall@10", "same_figure_recall@10", "mrr",
                               "ndcg@10")}
        summary["median_seconds"] = round(statistics.median(r["seconds"] for r in rows), 3)
        report["modes"][mode] = {"summary": summary, "questions": rows}
        print(f"{mode:7} {summary}")

    index.close()
    out = get_settings().evaluation_results_dir / f"retrieval_{golden.stem}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
