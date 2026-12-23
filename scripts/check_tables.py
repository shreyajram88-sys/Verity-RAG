"""Score extracted table figures against the hand-read sample.

Run after ingesting the report:
    .\\.venv\\Scripts\\python.exe -m scripts.check_tables
A figure counts only if page, row, column, value and unit all match.
"""

import hashlib
import json
import sys

from src.config import PROJECT_ROOT, get_settings

SAMPLE = PROJECT_ROOT / "evaluation" / "table_cells.jsonl"


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def matches(expected: dict, cell: dict) -> bool:
    rows = expected["row"] if isinstance(expected["row"], list) else [expected["row"]]
    heading = expected.get("no_section")
    return (cell["page"] == expected["page"]
            and cell["value"] == expected["value"]
            and all(part.lower() in cell["row"].lower() for part in rows)
            and not (heading and heading.lower() in cell["section"].lower())
            and expected["column"].lower() in cell["column"].lower()
            and (expected["unit"] is None or cell["unit"] == expected["unit"]))


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    settings = get_settings()
    report = settings.sample_documents_dir / "infosys_annual_report.pdf"  # the one read by hand
    name = hashlib.sha256(report.read_bytes()).hexdigest()[:16]
    runs = sorted(settings.processed_dir.glob(f"{name}-v*/cells.jsonl"),
                  key=lambda p: p.stat().st_mtime)
    if not runs:
        print("The Infosys report has not been ingested.")
        return 1
    cells, sample = read(runs[-1]), read(SAMPLE)
    misses = [e for e in sample if not any(matches(e, c) for c in cells)]
    for miss in misses:
        near = [(c["row"], c["column"], c["unit"]) for c in cells
                if c["page"] == miss["page"] and c["value"] == miss["value"]]
        print(f"miss p{miss['page']} {miss['row']} / {miss['column']} = {miss['value']} "
              f"[{miss['unit']}]; found as {near[:2]}")
    share = 1 - len(misses) / len(sample)
    print(f"{len(sample) - len(misses)}/{len(sample)} sampled cells correct ({share:.0%})")
    return 0 if share >= 0.9 else 1


if __name__ == "__main__":
    raise SystemExit(main())
