"""Answer every question with the local model and score what comes back.

Run:  .\\.venv\\Scripts\\python.exe -m scripts.eval_answers [question_file ...]
Files are names in evaluation/; golden_set.jsonl by default. Figures, citations
and declining are scored without a model judging them. Text answers are not
checked for correctness.
"""

import json
import statistics
import sys
import time

from src.agent.answer import open_answerer
from src.config import PROJECT_ROOT, get_settings
from src.eval.metrics import abstention_scores, cell_matches, citation_page_scores


def main() -> None:
    names = sys.argv[1:] or ["golden_set.jsonl"]
    items = [json.loads(line) for name in names
             for line in (PROJECT_ROOT / "evaluation" / name).read_text(encoding="utf-8").splitlines()]
    answerer = open_answerer()
    rows = []
    for item in items:
        start = time.perf_counter()
        result = answerer.answer(item["question"])
        row = {"id": item["id"], "question": item["question"], "answerable": item["answerable"],
               "expected": item["answer"], "abstained": result.abstained, "reason": result.reason,
               "answer": " ".join(s.text for s in result.sentences),
               "cited_pages": [c.page for c in result.citations],
               "seconds": round(time.perf_counter() - start, 2)}
        if item["answerable"]:
            values = item.get("values", [])
            if values:
                row["figures_right"] = not result.abstained and all(
                    cell_matches(row["answer"], v["value"], v["unit"]) for v in values)
                row["numbers_right"] = not result.abstained and all(
                    cell_matches(row["answer"], v["value"], None) for v in values)
            if not result.abstained:
                precision, recall = citation_page_scores(
                    row["cited_pages"], {e["page"] for e in item["evidence"]})
                row["citation_precision"], row["citation_recall"] = precision, recall
        rows.append(row)

    def mean(key):
        values = [r[key] for r in rows if key in r]
        return round(statistics.mean(values), 3) if values else None

    precision, recall = abstention_scores((r["answerable"], r["abstained"]) for r in rows)
    summary = {
        "questions": len(rows),
        "answered_when_answerable": sum(r["answerable"] and not r["abstained"] for r in rows),
        "answerable": sum(r["answerable"] for r in rows),
        "figures_right_with_unit": mean("figures_right"),
        "figures_right_any_unit": mean("numbers_right"),
        "citation_precision": mean("citation_precision"),
        "citation_recall": mean("citation_recall"),
        "abstention_recall": recall and round(recall, 3),
        "abstention_precision": precision and round(precision, 3),
        "median_seconds": round(statistics.median(r["seconds"] for r in rows), 2)}
    print(summary)
    stem = "_".join(name.removesuffix(".jsonl") for name in names)
    out = get_settings().evaluation_results_dir / f"answers_{stem}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "questions": rows}, indent=1,
                              ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
