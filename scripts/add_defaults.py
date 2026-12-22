"""Add every PDF in data/sample_documents to the running app, shared with everyone.

Start the server first, then:  .\\.venv\\Scripts\\python.exe -m scripts.add_defaults
Log in with the first account. Files already added are skipped. A PDF you delete stays deleted until you run this again.
"""

import time

import httpx

from scripts.session import log_in
from src.config import get_settings


def main() -> None:
    settings = get_settings()
    url = f"http://127.0.0.1:{settings.api_port}"
    with httpx.Client(base_url=url, timeout=120) as api:
        log_in(api)
        waiting = []
        for path in sorted(settings.sample_documents_dir.glob("*.pdf")):
            while True:
                with path.open("rb") as handle:
                    reply = api.post("/documents?shared=true",
                                     files={"file": (path.name, handle, "application/pdf")})
                if reply.status_code != 429:  # the queue is full: wait for room
                    break
                time.sleep(10)
            body = reply.json()
            print(f"{path.name}: {body.get('status', body.get('detail'))}", flush=True)
            if reply.is_success:
                waiting.append(body["document_id"])
        while True:
            states = [api.get(f"/documents/{i}").json() for i in waiting]
            busy = [s for s in states if s["status"] not in ("ready", "failed")]
            if not busy:
                break
            time.sleep(10)
        for state in states:
            print(f"{state['name']}: {state['status']} {state['error'] or ''}")


if __name__ == "__main__":
    main()
