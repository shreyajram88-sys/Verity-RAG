"""The ingestion process: parses one queued PDF at a time.

Run by the API, or alone:  python -m src.api.worker [parent_pid]
Parsing resumes from the last finished page batch after a crash or restart.
"""

import logging
import sys
import time

from src.api.jobs import MAX_ATTEMPTS, JobStore
from src.api.logs import event, setup_logs
from src.config import Settings, get_settings
from src.ingestion.pipeline import IngestError, ingest as ingest_pdf

log = logging.getLogger("verity.worker")


def process_one(store: JobStore, settings: Settings, ingest=ingest_pdf) -> bool:
    """Parse the next queued document. Returns False when there was nothing to do."""
    job = store.claim()
    if job is None:
        return False
    event(log, "parsing", document=job.document_id, attempt=job.attempts)
    start = time.perf_counter()
    try:
        report = ingest(job.path, settings.processed_dir, progress=lambda done, total:
                        store.update(job.document_id, done=done, total=total))
    except IngestError as error:  # the file itself is at fault: retrying cannot help
        store.update(job.document_id, status="failed", error=str(error))
    except Exception as error:
        log.exception("parsing %s failed", job.document_id)
        status = "failed" if job.attempts >= MAX_ATTEMPTS else "queued"
        store.update(job.document_id, status=status,
                     error=f"processing failed ({type(error).__name__})")
    else:
        warning = (f"{len(report.failed_pages)} of {report.pages} pages could not be read"
                   if report.failed_pages else None)
        store.update(job.document_id, status="parsed", folder=str(report.folder),
                     warning=warning, error=None)
        event(log, "parsed", document=job.document_id, pages=report.pages,
              failed_pages=len(report.failed_pages), seconds=round(time.perf_counter() - start, 1))
    return True


def main() -> None:
    import psutil

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    settings = get_settings()
    setup_logs(settings, "worker")
    store = JobStore(settings.data_dir / "jobs.db")
    parent = int(sys.argv[1]) if sys.argv[1:] else None
    store.requeue_interrupted()
    log.info("worker ready")
    while parent is None or psutil.pid_exists(parent):  # never outlive the API
        if not process_one(store, settings):
            time.sleep(1)


if __name__ == "__main__":
    main()
