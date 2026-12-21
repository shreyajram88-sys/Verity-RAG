"""Index the most recent ingestion output.

Run:  .\\.venv\\Scripts\\python.exe -m scripts.index_report
"""

import time

from src.config import get_settings
from src.retriever.index import open_index


def main() -> None:
    runs = sorted(get_settings().processed_dir.glob("*/chunks.jsonl"),
                  key=lambda p: p.stat().st_mtime)
    if not runs:
        raise SystemExit("No ingested document found.")
    index = open_index(rerank=False)
    start = time.time()
    added = index.add(runs[-1].parent, "infosys_annual_report.pdf")
    state = "already indexed" if added.skipped else f"indexed in {time.time() - start:.0f} s"
    print(f"{added.document_id} version {added.version}: {added.chunks} chunks, {state}")
    index.close()


if __name__ == "__main__":
    main()
