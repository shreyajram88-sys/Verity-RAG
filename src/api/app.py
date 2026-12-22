"""HTTP API: upload PDFs, follow their processing, and ask questions.

This process is the only one that opens the index (embedded Qdrant allows one).
All index and model work runs on a single "engine" thread, one task at a time.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse

import httpx
import pymupdf
from fastapi import FastAPI, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.agent.llm import ModelUnavailable
from src.agent.scope import named_documents
from src.api.highlight import find_evidence, mark_page
from src.api.history import History
from src.api.jobs import JobStore
from src.api.logs import event, request_id
from src.api.timing import collect
from src.config import LOCAL_HOSTS, PROJECT_ROOT, Settings, get_settings

log = logging.getLogger("verity.api")
CHAT_TIMEOUT = 240
_CHUNK = 1024 * 1024
FRONTEND = PROJECT_ROOT / "frontend"
# Files that make the page installable. They must be at the root: a service worker only
# covers the folder it is served from. Types are given because Windows can change them.
_APP_FILES = {"manifest.json": "application/manifest+json", "sw.js": "application/javascript",
              "icon-192.png": "image/png", "icon-512.png": "image/png",
              "icon-maskable-512.png": "image/png", "apple-touch-icon.png": "image/png"}
# The page loads only its own files.
_POLICY = ("default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; "
           "object-src 'none'")


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    document_ids: list[str] | None = Field(default=None, max_length=20)
    chat_id: int | None = None  # the chat this continues; none starts a new one

    @field_validator("question")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("the question is blank")
        return value.strip()


# What to mark on a page: figures as printed, and the answer's sentences.
Marks = Annotated[list[Annotated[str, Field(max_length=40)]], Query(max_length=6)]
Claims = Annotated[list[Annotated[str, Field(max_length=600)]], Query(max_length=6)]


def _event(name: str, data) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@lru_cache(maxsize=64)
def _inside(path: str, modified: int) -> tuple[int, str | None]:
    with pymupdf.open(path) as document:
        return document.page_count, (document.metadata.get("title") or "").strip()[:200] or None


def _file_facts(path: str) -> dict:
    try:
        status = os.stat(path)
        pages, title = _inside(path, status.st_mtime_ns)
        if title and re.search(r"(?:\b\w\b ){3}", title):  # letter-spaced junk
            title = None
        return {"size_bytes": status.st_size, "pages": pages, "title": title}
    except Exception:  # the original is gone or unreadable: the listing still works
        return {"size_bytes": None, "pages": None, "title": None}


@lru_cache(maxsize=1)
def _device() -> str:
    import torch  # slow the first time, so callers run this off the event loop

    return "GPU + CPU" if torch.cuda.is_available() else "CPU"


def _public(job) -> dict:
    return {**_file_facts(job.path), "document_id": job.document_id, "name": job.name, "status": job.status,
            "pages_done": job.done, "pages_total": job.total, "error": job.error,
            "warning": job.warning}


def _inspect(path: Path, max_pages: int) -> None:
    """A quick look before queueing, so obvious problems are reported at once."""
    try:  # read into memory: Windows cannot delete a file a failed open still holds
        with pymupdf.open(stream=path.read_bytes(), filetype="pdf") as document:
            encrypted, pages = document.needs_pass, document.page_count
    except Exception as error:
        raise HTTPException(422, "the PDF is corrupt") from error
    if encrypted:
        raise HTTPException(422, "the PDF is encrypted")
    if not 0 < pages <= max_pages:
        raise HTTPException(422, f"the PDF must have between 1 and {max_pages} pages")


async def _save_upload(file: UploadFile, settings: Settings) -> tuple[str, Path]:
    """Stream to a temporary file under a generated name, enforcing the size limit."""
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    temporary = settings.uploads_dir / f".{uuid.uuid4().hex}.part"
    digest, size = hashlib.sha256(), 0
    try:
        with temporary.open("wb") as out:
            while chunk := await file.read(_CHUNK):
                if size == 0 and not chunk.startswith(b"%PDF-"):
                    raise HTTPException(415, "only PDF files are accepted")
                size += len(chunk)
                if size > settings.max_upload_mb * 1024 * 1024:
                    raise HTTPException(413, f"the file is over {settings.max_upload_mb} MB")
                digest.update(chunk)
                out.write(chunk)
        if size == 0:
            raise HTTPException(415, "the file is empty")
        _inspect(temporary, settings.max_pages)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return digest.hexdigest()[:16], temporary


class Engine:
    """Owns the answerer and its index on one thread."""

    def __init__(self, factory):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="engine")
        self.factory, self._answerer = factory, None

    def _get(self):
        if self._answerer is None:
            self._answerer = self.factory()
        return self._answerer

    async def run(self, task):
        return await asyncio.get_running_loop().run_in_executor(
            self.pool, lambda: task(self._get()))


async def _index_parsed(store: JobStore, engine: Engine, poll_seconds: float) -> None:
    """Move documents the worker has parsed into the index."""
    while True:
        job = store.claim_parsed()
        if job is None:
            await asyncio.sleep(poll_seconds)
            continue
        try:
            await engine.run(lambda a: a.index.add(Path(job.folder), job.name))
            store.update(job.document_id, status="ready")
        except Exception:
            log.exception("indexing %s failed", job.document_id)
            store.update(job.document_id, status="failed", error="indexing failed")


async def _keep_worker_alive(state) -> None:
    while True:
        if state.worker is None or state.worker.poll() is not None:
            if state.worker is not None:
                log.warning("worker stopped (code %s); restarting", state.worker.returncode)
            state.worker = subprocess.Popen(
                [sys.executable, "-m", "src.api.worker", str(os.getpid())], cwd=PROJECT_ROOT)
        await asyncio.sleep(3)


def create_app(settings: Settings | None = None, answerer_factory=None,
               start_worker: bool = True, poll_seconds: float = 1.0) -> FastAPI:
    settings = settings or get_settings()
    if answerer_factory is None:
        from src.agent.answer import open_answerer as answerer_factory
    store = JobStore(settings.data_dir / "jobs.db")
    history = History(settings.data_dir / "history.db")

    def available(document_id: str) -> bool:
        job = store.get(document_id)
        return job is not None and job.status == "ready"

    def with_availability(entry: dict) -> dict:
        for document in entry["documents"]:
            document["available"] = available(document["document_id"])
        return entry

    def remember(question: Question, result, sources: list[dict]) -> dict:
        cited = [c.document_id for c in result.citations if c.document_id]
        ids = list(dict.fromkeys(cited or question.document_ids
                                 or [j.document_id for j in store.all() if j.status == "ready"]))
        documents = [{"document_id": i, "name": job.name} for i in ids if (job := store.get(i))]
        entry_id, chat_id = history.add(question.question, documents, {
            "sentences": [{"text": s.text, "labels": list(s.labels)} for s in result.sentences],
            "sources": sources, "abstained": result.abstained, "message": result.reason},
            question.chat_id, question.document_ids)
        return {"id": entry_id, "chat_id": chat_id}

    def sorry(documents: list[dict]) -> str:
        names = ", ".join(d["name"] for d in documents) or "that PDF"
        return (f"I'm sorry, {names} is no longer available. "
                "Please add it again to get your answers.")

    def deleted(documents: list[dict]) -> list[dict]:
        return [d for d in documents if not available(d["document_id"])]

    def plan(question: Question) -> tuple[str | None, list[str] | None]:
        """An apology if the PDF needed has gone, and which PDFs to try first.

        Ticked PDFs are the only ones used. Otherwise a chat keeps to the PDF it has been
        about, unless the question names another. A new chat has no preference.
        """
        used = history.documents(question.chat_id) if question.chat_id else []
        if question.document_ids:
            missing = [i for i in question.document_ids if not available(i)]
            known = {d["document_id"]: d for d in history.documents()}
            return (sorry([known[i] for i in missing if i in known]) if missing else None,
                    question.document_ids)
        ready = [{"document_id": j.document_id, "name": j.name}
                 for j in store.all() if j.status == "ready"]
        if not used or named_documents(question.question, ready):
            return None, None
        missing = deleted(used)
        named = named_documents(question.question, missing)
        if named or len(missing) == len(used):
            return sorry([d for d in missing if not named or d["document_id"] in named]), None
        return None, [i for i in history.last_answered(question.chat_id) if available(i)] or None

    def respond(answerer, question: Question, first: list[str] | None, asked: float):
        """The result, how long it waited its turn, and the time each step took."""
        waited = round((time.perf_counter() - asked) * 1000)
        with collect() as steps:
            result = _best(answerer, question, first)
        return result, waited, steps

    def _best(answerer, question: Question, first: list[str] | None):
        result = answerer.answer(question.question, first)
        if result.abstained and first and not question.document_ids:
            wider = answerer.answer(question.question, None)  # perhaps another PDF knows
            if not wider.abstained:
                return wider
        return result

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        state = app.state
        state.engine, state.worker, state.chats = Engine(answerer_factory), None, 0
        store.requeue_interrupted("indexing", "parsed")
        # Documents indexed from the command line also belong in the list.
        for document in await state.engine.run(lambda a: a.index.documents()):
            if store.get(document["document_id"]) is None:
                sample = settings.sample_documents_dir / document["name"]
                store.create(document["document_id"], document["name"], sample, status="ready")
        tasks = [asyncio.create_task(_index_parsed(store, state.engine, poll_seconds))]
        if start_worker:
            tasks.append(asyncio.create_task(_keep_worker_alive(state)))
        yield
        for task in tasks:
            task.cancel()
        if state.worker is not None:
            state.worker.terminate()
        state.engine.pool.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="Verity RAG", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        """Another website open in the browser must not be able to drive this API."""
        origin = request.headers.get("origin")
        if origin and urlparse(origin).hostname not in LOCAL_HOSTS:
            return JSONResponse({"detail": "cross-site requests are not allowed"}, 403)
        response = await call_next(request)
        # Swagger loads from a CDN, and the browser's PDF viewer needs its own rules.
        if not request.url.path.startswith(("/docs", "/openapi")) and not \
                request.url.path.endswith("/file"):
            response.headers["Content-Security-Policy"] = _POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.middleware("http")
    async def log_request(request: Request, call_next):
        """Give each request an id, returned to the browser and written with all its log lines."""
        identity, start = uuid.uuid4().hex[:12], time.perf_counter()
        request.state.id = identity
        token = request_id.set(identity)
        try:
            response = await call_next(request)
        finally:
            request_id.reset(token)
        response.headers["X-Request-ID"] = identity
        if not request.url.path.startswith("/static"):
            event(log, "request", request_id=identity, method=request.method,
                  path=request.url.path, status=response.status_code,
                  ms=round((time.perf_counter() - start) * 1000))
        return response

    app.mount("/static", StaticFiles(directory=FRONTEND), name="static")

    @app.get("/", include_in_schema=False)
    async def page():
        return FileResponse(FRONTEND / "index.html")

    def add_app_file(name: str, kind: str) -> None:
        headers = {"Cache-Control": "no-cache"}
        if name == "sw.js":
            headers["Service-Worker-Allowed"] = "/"

        @app.get(f"/{name}", include_in_schema=False)
        async def app_file():
            return FileResponse(FRONTEND / name, media_type=kind, headers=headers)

    for name, kind in _APP_FILES.items():
        add_app_file(name, kind)

    def known(document_id: str):
        job = store.get(document_id)
        if job is None:
            raise HTTPException(404, "unknown document")
        return job

    @app.get("/health")
    async def health(request: Request):
        version = None
        try:
            async with httpx.AsyncClient(timeout=2) as client:
                reply = await client.get(settings.ollama_url + "/api/version")
                model = reply.is_success
                version = reply.json().get("version") if model else None
        except (httpx.HTTPError, ValueError):
            model = False
        worker = request.app.state.worker
        return {"status": "ok" if model else "degraded", "model_server": model,
                "model_version": version, "model": settings.llm_model,
                "storage": str(settings.data_dir), "device": await asyncio.to_thread(_device),
                "vector_store": f"Qdrant ({settings.qdrant_mode})",
                "worker_running": worker is not None and worker.poll() is None,
                "documents_ready": sum(j.status == "ready" for j in store.all()),
                "queued": store.waiting()}

    @app.post("/documents", status_code=202)
    async def upload(file: UploadFile, response: Response):
        document_id, temporary = await _save_upload(file, settings)
        existing = store.get(document_id)
        if existing and existing.status != "failed":
            temporary.unlink()
            response.status_code = 200
            return _public(existing)
        if store.waiting() >= settings.max_queued:
            temporary.unlink()
            raise HTTPException(429, "too many documents are waiting; try again later")
        target = settings.uploads_dir / f"{document_id}.pdf"
        os.replace(temporary, target)
        name = Path((file.filename or "document.pdf").replace("\\", "/")).name[:200]
        store.create(document_id, name, target)
        return _public(store.get(document_id))

    @app.get("/documents")
    async def documents():
        return [_public(job) for job in store.all()]

    @app.get("/documents/{document_id}")
    async def document(document_id: str):
        return _public(known(document_id))

    @app.delete("/documents/{document_id}", status_code=204)
    async def delete(document_id: str, request: Request):
        job = known(document_id)
        if job.status in ("parsing", "indexing"):
            raise HTTPException(409, "the document is being processed; delete it afterwards")
        await request.app.state.engine.run(lambda a: a.index.delete(document_id))
        store.delete(document_id)
        (settings.uploads_dir / f"{document_id}.pdf").unlink(missing_ok=True)
        for extracted in settings.processed_dir.glob(f"{document_id}-v*"):
            shutil.rmtree(extracted)  # the document's text and figure images

    @contextmanager
    def opened_page(document_id: str, number: int):
        job = known(document_id)
        if not Path(job.path).is_file():
            raise HTTPException(404, "the original file is not available")
        with pymupdf.open(job.path) as source:
            if not 1 <= number <= source.page_count:
                raise HTTPException(404, "no such page")
            yield source[number - 1]

    @app.get("/documents/{document_id}/pages/{number}.png")
    def page_image(document_id: str, number: int, mark: Marks = [], about: Claims = []):
        with opened_page(document_id, number) as page:
            if mark or about:  # drawn on a throwaway copy; the file is not changed
                mark_page(page, find_evidence(page, about, mark))
            image = page.get_pixmap(dpi=130).tobytes("png")
        return Response(image, media_type="image/png")

    @app.get("/documents/{document_id}/pages/{number}/evidence")
    def page_evidence(document_id: str, number: int, mark: Marks = [], about: Claims = []):
        """What would be marked: the text, how far down it is, and how well it matches."""
        with opened_page(document_id, number) as page:
            found = find_evidence(page, about, mark)
        return {"passages": [p.text for p in found.passages], "figures": len(found.figures),
                "has_text": found.has_text, "close": found.close, "top": found.top}

    @app.get("/chats")
    async def chats():
        return [with_availability(chat) for chat in history.chats()]

    @app.get("/chats/{chat_id}")
    async def one_chat(chat_id: int):
        found = history.chat(chat_id)
        if found is None:
            raise HTTPException(404, "no such chat")
        return with_availability(found)

    @app.delete("/chats/{chat_id}", status_code=204)
    async def forget_one(chat_id: int):
        history.delete(chat_id)

    @app.delete("/chats", status_code=204)
    async def forget_all():
        history.delete()

    @app.get("/documents/{document_id}/file")
    def original(document_id: str):
        job = known(document_id)
        if not Path(job.path).is_file():
            raise HTTPException(404, "the original file is not available")
        return FileResponse(job.path, media_type="application/pdf", filename=job.name,
                            content_disposition_type="inline")

    @app.post("/chat")
    async def chat(body: Question, request: Request):
        state = request.app.state
        if state.chats >= settings.max_chat_queue:
            raise HTTPException(429, "too many questions are waiting; try again shortly")
        state.chats += 1
        identity, asked = request.state.id, time.perf_counter()

        def record(outcome: str, waited: int = 0, steps: dict | None = None, documents=()) -> None:
            event(log, "answer", request_id=identity, outcome=outcome, waited_ms=waited,
                  steps_ms=steps or {}, documents=sorted(set(documents)),
                  ms=round((time.perf_counter() - asked) * 1000))

        async def stream():
            try:
                apology, first = plan(body)
                result, waited, steps = (None, 0, {}) if apology else await asyncio.wait_for(
                    state.engine.run(lambda a: respond(a, body, first, asked)), CHAT_TIMEOUT)
                if result and result.abstained and not body.document_ids:
                    # Better than "not found" when the question names a PDF that was deleted.
                    lost = deleted(history.documents())
                    named = named_documents(body.question, lost)
                    if named:
                        apology = sorry([d for d in lost if d["document_id"] in named])
                if apology:
                    record("unavailable", waited, steps)
                    yield _event("unavailable", {"message": apology})
                    yield _event("done", {})
                    return
                # Sentences are sent only after each has been checked.
                if result.abstained:
                    yield _event("abstain", {"message": result.reason})
                for sentence in result.sentences:
                    yield _event("sentence", {"text": sentence.text, "labels": sentence.labels})
                sources = [{"label": c.label, "page": c.page, "printed_page": c.printed_page,
                            "document_id": c.document_id, "figures": c.figures}
                           for c in result.citations]
                record("not found" if result.abstained else "answered", waited, steps,
                       [s["document_id"] for s in sources])
                yield _event("sources", sources)
                yield _event("saved", remember(body, result, sources))
                yield _event("done", {})
            except ModelUnavailable as error:
                record("model unavailable")
                yield _event("error", {"message": str(error)})
            except TimeoutError:
                record("timed out")
                yield _event("error", {"message": "the answer took too long"})
            except Exception:
                log.exception("chat failed", extra={"details": {"request_id": identity}})
                yield _event("error", {
                    "message": f"something went wrong (reference {identity}, in the log)"})
            finally:
                state.chats -= 1

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})

    return app
