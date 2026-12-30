"""HTTP API: upload PDFs, follow their processing, and ask questions.

This process is the only one that opens the index (embedded Qdrant allows one).
All index and model work runs on a single "engine" thread, one task at a time.
"""

import asyncio
import hashlib
import json
import hmac
import logging
import os
import re
import shutil
import signal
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
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.agent.llm import ModelUnavailable
from src.agent.scope import named_documents
from src.api.accounts import SESSION_SECONDS, AccountError, Accounts, User
from src.api.highlight import find_evidence, mark_page
from src.api.history import History
from src.api.jobs import JobStore
from src.api.library import EVERYONE, Library, answerer_for
from src.api.logs import event, request_id
from src.api.timing import collect
from src.config import LOCAL_HOSTS, PROJECT_ROOT, Settings, get_settings
from src.ingestion.backup_torch import reader_environment

log = logging.getLogger("verity.api")
CHAT_TIMEOUT = 240
_QUICK_START = 1  # seconds; a slower start goes on while the page is already open
_STILL_STARTING = 10  # seconds between telling a waiting question so
_CHUNK = 1024 * 1024
MAX_BODY = 64 * 1024  # of any request that is not a PDF
FRONTEND = PROJECT_ROOT / "frontend"
# Files that make the page installable. They must be at the root: a service worker only
# covers the folder it is served from. Types are given because Windows can change them.
_APP_FILES = {"manifest.json": "application/manifest+json", "sw.js": "application/javascript",
              "icon-192.png": "image/png", "icon-512.png": "image/png",
              "icon-maskable-512.png": "image/png", "apple-touch-icon.png": "image/png"}
# What can be opened without logging in. Everything else, including new routes, needs a login.
_PUBLIC = {"/", "/health", "/account", "/account/login", "/account/logout", "/account/recover",
           *(f"/{name}" for name in _APP_FILES)}
COOKIE = "verity_session"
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


Secret = Annotated[str, Field(max_length=200)]


class Login(BaseModel):
    username: Secret
    password: Secret


class SignUp(Login):
    invite: Secret = ""


class NewPassword(BaseModel):
    current: Secret
    new: Secret


class Password(BaseModel):
    password: Secret


class SignUps(BaseModel):
    open: bool


class Recovery(Login):
    code: Secret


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
    from src.retriever.encoders import torch_blocked  # slow, so callers run this off the event loop

    if torch_blocked():
        return "CPU"
    import torch

    return "GPU + CPU" if torch.cuda.is_available() else "CPU"


def _public(job, name: str) -> dict:
    return {**_file_facts(job.path), "document_id": job.document_id, "name": name, "status": job.status,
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


def _give_up() -> None:
    """Stop the server as Ctrl+C does. scripts.background then starts it again."""
    signal.raise_signal(signal.SIGINT)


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


async def _keep_worker_alive(state, settings: Settings) -> None:
    while True:
        if state.worker is None or state.worker.poll() is not None:
            if state.worker is not None:
                log.warning("worker stopped (code %s); restarting", state.worker.returncode)
            state.worker = subprocess.Popen(
                [sys.executable, "-m", "src.api.worker", str(os.getpid())], cwd=PROJECT_ROOT,
                env=await asyncio.to_thread(reader_environment, settings))
        await asyncio.sleep(3)


def create_app(settings: Settings | None = None, answerer_factory=None,
               start_worker: bool = True, poll_seconds: float = 1.0) -> FastAPI:
    settings = settings or get_settings()
    if answerer_factory is None:
        from src.agent.answer import open_answerer as answerer_factory
    store = JobStore(settings.data_dir / "jobs.db")
    all_history = History(settings.data_dir / "history.db")
    accounts = Accounts(settings.data_dir / "accounts.db")
    library = Library(settings.data_dir / "accounts.db")

    def settle_older_data() -> None:
        """What was there before accounts: PDFs are shared, chats go to the first account."""
        library.share_unowned([(job.document_id, job.name) for job in store.all()])
        if first := accounts.first():
            all_history.give_unowned_to(first.id)

    def visible(user: User) -> dict[str, str]:
        """The PDFs this person can use that are still here, by the names they know."""
        names = library.names(user.id)
        return {job.document_id: names[job.document_id] for job in store.all()
                if job.document_id in names}

    def ready_for(user: User) -> dict[str, str]:
        names = library.names(user.id)
        return {job.document_id: names[job.document_id] for job in store.all()
                if job.status == "ready" and job.document_id in names}

    def with_availability(entry: dict, ready: dict[str, str]) -> dict:
        for document in entry["documents"]:
            document["available"] = document["document_id"] in ready
        return entry

    def remember(user: User, question: Question, result, sources: list[dict]) -> dict:
        history, names = all_history.of(user.id), visible(user)
        cited = [c.document_id for c in result.citations if c.document_id]
        ids = list(dict.fromkeys(cited or question.document_ids
                                 or ready_for(user)))
        documents = [{"document_id": i, "name": names[i]} for i in ids if i in names]
        entry_id, chat_id = history.add(question.question, documents, {
            "sentences": [{"text": s.text, "labels": list(s.labels)} for s in result.sentences],
            "sources": sources, "abstained": result.abstained, "message": result.reason},
            question.chat_id, question.document_ids)
        return {"id": entry_id, "chat_id": chat_id}

    def sorry(documents: list[dict]) -> str:
        names = ", ".join(d["name"] for d in documents) or "that PDF"
        return (f"I'm sorry, {names} is no longer available. "
                "Please add it again to get your answers.")

    def plan(user: User, question: Question) -> tuple[str | None, list[str] | None]:
        """An apology if the PDF needed has gone, and which PDFs to try first.

        Ticked PDFs are the only ones used. Otherwise a chat keeps to the PDF it has been
        about, unless the question names another. A new chat has no preference.
        """
        history, here = all_history.of(user.id), ready_for(user)
        used = history.documents(question.chat_id) if question.chat_id else []
        if question.document_ids:
            missing = [i for i in question.document_ids if i not in here]
            known = {d["document_id"]: d for d in history.documents()}
            return (sorry([known[i] for i in missing if i in known]) if missing else None,
                    question.document_ids)
        ready = [{"document_id": i, "name": name} for i, name in here.items()]
        if not used or named_documents(question.question, ready):
            return None, None
        missing = [d for d in used if d["document_id"] not in here]
        named = named_documents(question.question, missing)
        if named or len(missing) == len(used):
            return sorry([d for d in missing if not named or d["document_id"] in named]), None
        return None, [i for i in history.last_answered(question.chat_id) if i in here] or None

    def respond(answerer, names: dict[str, str], question: Question, first: list[str] | None,
                asked: float):
        """The result, how long it waited its turn, and the time each step took."""
        waited = round((time.perf_counter() - asked) * 1000)
        with collect() as steps:
            result = _best(answerer_for(answerer, names), question, first)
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
        state.changing = asyncio.Lock()  # one PDF is added or deleted at a time
        state.waiting, state.asked = {}, {}  # by account: since when, and the last hour's
        store.requeue_interrupted("indexing", "parsed")
        state.ready = asyncio.Event()
        tasks = []

        async def load() -> None:
            """Just after a login this takes minutes, so the page is opened without waiting for it."""
            try:
                found = await state.engine.run(lambda a: a.index.documents())
                # Documents indexed from the command line also belong in the list.
                for document in found:
                    if store.get(document["document_id"]) is None:
                        sample = settings.sample_documents_dir / document["name"]
                        store.create(document["document_id"], document["name"], sample,
                                     status="ready")
                settle_older_data()
            except Exception:
                log.exception("Verity could not load, so it stops")
                _give_up()
                return
            tasks.append(asyncio.create_task(_index_parsed(store, state.engine, poll_seconds)))
            if start_worker:
                tasks.append(asyncio.create_task(_keep_worker_alive(state, settings)))
            state.ready.set()
            log.info("ready for questions")

        loading = asyncio.create_task(load())
        tasks.append(loading)
        await asyncio.wait({loading}, timeout=_QUICK_START)
        yield
        for task in tasks:
            task.cancel()
        if state.worker is not None:
            state.worker.terminate()
        state.engine.pool.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="Verity RAG", lifespan=lifespan)
    public_host = urlparse(settings.public_url).hostname
    ours = LOCAL_HOSTS | ({public_host} if public_host else set())
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[
        "127.0.0.1", "localhost", "[::1]", *([public_host] if public_host else [])])

    def from_outside(request: Request) -> bool:
        """Through the public link. The tunnel runs on this computer, so its address looks local."""
        return request.url.hostname not in LOCAL_HOSTS or any(
            name in request.headers for name in ("x-forwarded-for", "x-forwarded-host"))

    @app.middleware("http")
    async def login_needed(request: Request, call_next):
        user = accounts.who(request.cookies.get(COOKIE))
        request.state.user = user
        path = request.url.path
        open_to_all = path in _PUBLIC or path.startswith("/static/")
        if user is None and not open_to_all:
            return JSONResponse({"detail": "please log in"}, 401)
        # Refused here, before the file is read.
        if path == "/documents" and request.method == "POST" and not may_add(user):
            return JSONResponse({"detail": "only the owner can add PDFs here. To use your own, "
                                           "set up Verity on your own computer"}, 403)
        response = await call_next(request)
        if not open_to_all or path.startswith("/account"):
            response.headers["Cache-Control"] = "no-store"  # nothing private stays in the browser
        return response

    @app.middleware("http")
    async def small_requests_only(request: Request, call_next):
        """Only a PDF may be large. Anyone can send a request, so the size is checked first."""
        if request.method in ("POST", "PUT", "PATCH") and request.url.path != "/documents":
            length = request.headers.get("content-length")
            if length is None and "transfer-encoding" in request.headers:
                return JSONResponse({"detail": "the size of the request is missing"}, 411)
            if length and (not length.isdecimal() or int(length) > MAX_BODY):
                return JSONResponse({"detail": "the request is too large"}, 413)
        return await call_next(request)

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        """Another website open in the browser must not be able to drive this API."""
        origin = request.headers.get("origin")
        if origin and urlparse(origin).hostname not in ours:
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
        if not public_host:
            return FileResponse(FRONTEND / "index.html")
        link = settings.public_url  # previews of a shared link need full addresses
        extra = (f'<meta property="og:url" content="{link}/">\n'
                 f'<meta property="og:image" content="{link}/icon-512.png">\n</head>')
        html = (FRONTEND / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html.replace("</head>", extra, 1))

    def add_app_file(name: str, kind: str) -> None:
        headers = {"Cache-Control": "no-cache"}
        if name == "sw.js":
            headers["Service-Worker-Allowed"] = "/"

        @app.get(f"/{name}", include_in_schema=False)
        async def app_file():
            return FileResponse(FRONTEND / name, media_type=kind, headers=headers)

    for name, kind in _APP_FILES.items():
        add_app_file(name, kind)

    @app.exception_handler(AccountError)
    async def account_refused(request: Request, error: AccountError):
        return JSONResponse({"detail": str(error)}, error.status)

    def logged_in(request: Request, user: User, content: dict, status: int = 200) -> JSONResponse:
        """Answer with a new login, replacing the one this browser had."""
        if old := request.cookies.get(COOKIE):
            accounts.end_session(old)
        response = JSONResponse({"username": user.name, **content}, status)
        response.set_cookie(COOKIE, accounts.start_session(user.id), max_age=SESSION_SECONDS,
                            httponly=True, samesite="strict", path="/",
                            secure=request.url.scheme == "https" or from_outside(request))
        return response

    @app.get("/account")
    def account(request: Request):
        user = request.state.user
        return {"username": user.name if user else None, "first": accounts.first() is None,
                "invite": invite_link() if user and public_host and is_first(user) else None,
                "owner": bool(user) and is_first(user), "can_add": bool(user) and may_add(user),
                # For the owner's button, and so that visitors see the sign-up form first.
                "open": accounts.is_open() and (from_outside(request) if user is None
                                                else is_first(user))}

    def invite_link(renew: bool = False) -> str:
        return f"{settings.public_url}/#invite={accounts.invite(renew)}"

    @app.post("/account/invite")
    def new_invite(request: Request):
        if not public_host or not is_first(request.state.user):
            raise HTTPException(403, "only the first account can make invite links")
        return {"invite": invite_link(renew=True)}

    @app.post("/account/sign-ups")
    def open_or_close_sign_ups(body: SignUps, request: Request):
        if not public_host or not is_first(request.state.user):
            raise HTTPException(403, "only the first account can open or close sign-ups")
        accounts.set_open(body.open)
        return {"open": body.open}

    def may_sign_up(request: Request, invite: str) -> None:
        """From outside, the owner decides: open to anyone, or only with the invite link."""
        if not from_outside(request):
            return
        if accounts.first() is None:
            raise AccountError("The first account has to be created on the computer Verity "
                               "runs on.", 403)
        if not accounts.is_open() and not hmac.compare_digest(
                invite.encode(), accounts.invite().encode()):
            raise AccountError("New accounts are closed right now. If you were sent an invite "
                               "link, please open it to create one.", 403)

    def address(request: Request) -> str:
        return request.client.host if request.client else ""

    # These check passwords, which is slow on purpose, so they run off the event loop.
    @app.post("/account", status_code=201)
    def sign_up(body: SignUp, request: Request):
        may_sign_up(request, body.invite)
        user, code = accounts.sign_up(body.username, body.password,
                                      address(request) if from_outside(request) else "")
        settle_older_data()
        return logged_in(request, user, {"recovery_code": code}, 201)

    @app.post("/account/login")
    def log_in(body: Login, request: Request):
        return logged_in(request, accounts.log_in(
            body.username, body.password, address(request)), {})

    @app.post("/account/logout", status_code=204)
    def log_out(request: Request):
        accounts.end_session(request.cookies.get(COOKIE, ""))
        response = Response(status_code=204)
        response.delete_cookie(COOKIE, httponly=True, samesite="strict", path="/")
        return response

    @app.post("/account/password")
    def change_password(body: NewPassword, request: Request):
        accounts.change_password(request.state.user, body.current, body.new, address(request))
        return logged_in(request, request.state.user, {})

    @app.post("/account/delete", status_code=204)
    async def delete_account(body: Password, request: Request):
        """The account, its chats and the PDFs nobody else has."""
        user, state = request.state.user, request.app.state
        if is_first(user):  # the next account would take over the shared PDFs
            raise HTTPException(403, "the first account looks after Verity, so it can't be deleted")
        await asyncio.to_thread(accounts.check, user, body.password, address(request))
        async with state.changing:
            mine = library.added_by(user.id)
            if is_waiting(user) or any(
                    (job := store.get(i)) and job.status in ("parsing", "indexing") for i in mine):
                raise HTTPException(409, "Verity is still working for you. Please try again in "
                                         "a minute.")
            accounts.delete(user)  # first, so nothing new can be added
            all_history.of(user.id).delete()
            state.asked.pop(user.id, None)
            for document_id in mine:
                await give_up(document_id, [user.id])
        response = Response(status_code=204)
        response.delete_cookie(COOKIE, httponly=True, samesite="strict", path="/")
        return response

    @app.post("/account/recover")
    def recover(body: Recovery, request: Request):
        user, code = accounts.recover(body.username, body.code, body.password,
                                      address(request))
        return logged_in(request, user, {"recovery_code": code})

    def is_first(user: User) -> bool:
        return accounts.first() == user

    def may_add(user: User) -> bool:
        """With a public link, only the owner and accounts the owner chose on this computer
        (scripts.allow_adding): other people's files should not be kept here."""
        return not public_host or is_first(user) or accounts.can_add(user)

    def is_waiting(user: User) -> bool:
        since = app.state.waiting.get(user.id)
        return since is not None and time.monotonic() - since < CHAT_TIMEOUT

    def take_turn(user: User) -> None:
        """One question at a time, and so many an hour, so one visitor can't hold up the rest."""
        now, limit = time.monotonic(), settings.visitor_questions_per_hour
        asked = [t for t in app.state.asked.get(user.id, []) if now - t < 3600]
        if is_waiting(user):
            raise HTTPException(429, "please wait for your last answer first")
        if len(asked) >= limit:
            minutes = int((3600 - now + asked[0]) // 60) + 1
            raise HTTPException(429, f"you can ask {limit} questions an hour. Please try again "
                                     f"in {minutes} minute{'s' if minutes > 1 else ''}")
        app.state.asked[user.id] = [*asked, now]
        app.state.waiting[user.id] = now

    def known(user: User, document_id: str):
        """The PDF, if this person can see it. Other people's look as if they did not exist."""
        job = store.get(document_id)
        if job is None or document_id not in library.names(user.id):
            raise HTTPException(404, "unknown document")
        return job

    def describe(user: User, job) -> dict:
        shared = library.has(EVERYONE, job.document_id)
        return {**_public(job, library.names(user.id)[job.document_id]), "shared": shared,
                "can_delete": is_first(user) or library.has(user.id, job.document_id)}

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
        if request.state.user is None and from_outside(request):
            return {"status": "ok" if model else "degraded"}
        worker, ready = request.app.state.worker, request.app.state.ready.is_set()
        found = {"status": "ok" if model else "degraded", "model_server": model,
                 "model_version": version, "model": settings.llm_model,
                 "ready": ready,
                 "device": await asyncio.to_thread(_device) if ready else "Starting",
                 "vector_store": f"Qdrant ({settings.qdrant_mode})",
                 "worker_running": worker is not None and worker.poll() is None}
        if user := request.state.user:
            where = str(settings.data_dir) if may_add(user) else "The owner's computer"
            found |= {"storage": where, "documents_ready": len(ready_for(user)),
                      "queued": store.waiting()}
        return found

    @app.post("/documents", status_code=202)
    async def upload(file: UploadFile, request: Request, response: Response, shared: bool = False):
        user = request.state.user
        if shared and not is_first(user):
            raise HTTPException(403, "only the first account can share a PDF with everyone")
        owner = EVERYONE if shared else user.id
        document_id, temporary = await _save_upload(file, settings)
        name = Path((file.filename or "document.pdf").replace("\\", "/")).name[:200]
        async with request.app.state.changing:
            existing = store.get(document_id)
            if existing and existing.status != "failed":
                temporary.unlink()
                had = document_id in library.names(user.id)
                if shared or not had:
                    library.add(owner, document_id, name)
                response.status_code = 200 if had else 202
                return describe(user, existing)
            if store.waiting() >= settings.max_queued:
                temporary.unlink()
                raise HTTPException(429, "too many documents are waiting; try again later")
            target = settings.uploads_dir / f"{document_id}.pdf"
            os.replace(temporary, target)
            library.add(owner, document_id, name)  # first, so it is never without an owner
            store.create(document_id, name, target)
            return describe(user, store.get(document_id))

    @app.get("/documents")
    def documents(request: Request):
        names = library.names(request.state.user.id)
        return [describe(request.state.user, job) for job in store.all()
                if job.document_id in names]

    @app.get("/documents/{document_id}")
    def document(document_id: str, request: Request):
        return describe(request.state.user, known(request.state.user, document_id))

    @app.delete("/documents/{document_id}", status_code=204)
    async def delete(document_id: str, request: Request):
        user = request.state.user
        async with request.app.state.changing:
            job = known(user, document_id)
            if not describe(user, job)["can_delete"]:
                raise HTTPException(403, "this PDF is shared with everyone, so it can't be deleted")
            owners = [user.id, EVERYONE] if is_first(user) else [user.id]
            if job.status in ("parsing", "indexing") and not (
                    set(library.owners(document_id)) - set(owners)):
                raise HTTPException(409, "the document is being processed; delete it afterwards")
            await give_up(document_id, owners)

    async def give_up(document_id: str, owners: list[int]) -> None:
        """Take a PDF from these owners, and delete it when nobody else has it."""
        if not set(library.owners(document_id)) - set(owners):
            await app.state.engine.run(lambda a: a.index.delete(document_id))
            store.delete(document_id)
            (settings.uploads_dir / f"{document_id}.pdf").unlink(missing_ok=True)
            for extracted in settings.processed_dir.glob(f"{document_id}-v*"):
                shutil.rmtree(extracted)  # the document's text and figure images
        for owner in owners:  # last, so it is never without an owner
            library.remove(owner, document_id)

    @contextmanager
    def opened_page(user: User, document_id: str, number: int):
        job = known(user, document_id)
        if not Path(job.path).is_file():
            raise HTTPException(404, "the original file is not available")
        with pymupdf.open(job.path) as source:
            if not 1 <= number <= source.page_count:
                raise HTTPException(404, "no such page")
            yield source[number - 1]

    @app.get("/documents/{document_id}/pages/{number}.png")
    def page_image(document_id: str, number: int, request: Request, mark: Marks = [],
                   about: Claims = []):
        with opened_page(request.state.user, document_id, number) as page:
            if mark or about:  # drawn on a throwaway copy; the file is not changed
                mark_page(page, find_evidence(page, about, mark))
            image = page.get_pixmap(dpi=130).tobytes("png")
        return Response(image, media_type="image/png")

    @app.get("/documents/{document_id}/pages/{number}/evidence")
    def page_evidence(document_id: str, number: int, request: Request, mark: Marks = [],
                      about: Claims = []):
        """What would be marked: the text, how far down it is, and how well it matches."""
        with opened_page(request.state.user, document_id, number) as page:
            found = find_evidence(page, about, mark)
        return {"passages": [p.text for p in found.passages], "figures": len(found.figures),
                "has_text": found.has_text, "close": found.close, "top": found.top}

    @app.get("/chats")
    def chats(request: Request):
        ready = ready_for(request.state.user)
        return [with_availability(chat, ready)
                for chat in all_history.of(request.state.user.id).chats()]

    @app.get("/chats/{chat_id}")
    def one_chat(chat_id: int, request: Request):
        found = all_history.of(request.state.user.id).chat(chat_id)
        if found is None:
            raise HTTPException(404, "no such chat")
        return with_availability(found, ready_for(request.state.user))

    @app.delete("/chats/{chat_id}", status_code=204)
    def forget_one(chat_id: int, request: Request):
        all_history.of(request.state.user.id).delete(chat_id)

    @app.delete("/chats", status_code=204)
    def forget_all(request: Request):
        all_history.of(request.state.user.id).delete()

    @app.get("/documents/{document_id}/file")
    def original(document_id: str, request: Request):
        user = request.state.user
        job = known(user, document_id)
        if not Path(job.path).is_file():
            raise HTTPException(404, "the original file is not available")
        return FileResponse(job.path, media_type="application/pdf",
                            filename=library.names(user.id)[document_id],
                            content_disposition_type="inline")

    @app.post("/chat")
    async def chat(body: Question, request: Request):
        state, user = request.app.state, request.state.user
        if state.chats >= settings.max_chat_queue:
            raise HTTPException(429, "too many questions are waiting; try again shortly")
        if not may_add(user):  # a visitor
            take_turn(user)
        state.chats += 1
        identity, asked = request.state.id, time.perf_counter()

        def record(outcome: str, waited: int = 0, steps: dict | None = None, documents=()) -> None:
            event(log, "answer", request_id=identity, outcome=outcome, waited_ms=waited,
                  steps_ms=steps or {}, documents=sorted(set(documents)),
                  ms=round((time.perf_counter() - asked) * 1000))

        async def stream():
            try:
                while not state.ready.is_set():
                    yield _event("starting", {})
                    try:
                        await asyncio.wait_for(state.ready.wait(), _STILL_STARTING)
                    except TimeoutError:
                        pass
                apology, first = plan(user, body)
                names = visible(user)
                result, waited, steps = (None, 0, {}) if apology else await asyncio.wait_for(
                    state.engine.run(lambda a: respond(a, names, body, first, asked)), CHAT_TIMEOUT)
                if result and result.abstained and not body.document_ids:
                    # Better than "not found" when the question names a PDF that was deleted.
                    lost = [d for d in all_history.of(user.id).documents()
                            if d["document_id"] not in ready_for(user)]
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
                yield _event("saved", remember(user, body, result, sources))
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
                state.waiting.pop(user.id, None)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})

    return app
