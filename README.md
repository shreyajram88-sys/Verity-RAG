# Verity RAG

A local, zero-cost question-answering application for financial and technical PDFs, with page citations.

**Current stage: Phase 2 (ingestion) built; tables scored 80% on the latest random sample, below the 90% target** (see `PROJECT_STATUS.md`). Search, cited answering and the API (Phases 3 to 5) are built. The web page (Phase 6) is built. The plan is in [docs/REVISED_PLAN.md](docs/REVISED_PLAN.md); it supersedes the older files in `docs/`.

## Rules

- No paid APIs. Models run locally (Ollama and Hugging Face downloads).
- Version control is local Git only.
- Smart App Control is on: run tools as `python -m <tool>` and check for blocks after every install.

## Setup

Run from the project root. Python 3.13 and [Ollama](https://ollama.com) with `qwen3.5:4b` are required.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
```

```powershell
.\.venv\Scripts\python.exe -m scripts.check_env
```

```powershell
.\.venv\Scripts\python.exe -m scripts.smoke_models
```

```powershell
.\.venv\Scripts\python.exe -m pytest
```

## Ingest a report

```powershell
.\.venv\Scripts\python.exe -m src.ingestion.pipeline data\sample_documents\infosys_annual_report.pdf
```

```powershell
.\.venv\Scripts\python.exe -m scripts.check_tables
```

## Index and compare search

```powershell
.\.venv\Scripts\python.exe -m scripts.index_report
```

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_retrieval
```

## Ask a question

Ollama must be running.

```powershell
.\.venv\Scripts\python.exe -m src.agent.answer "What was consolidated revenue in fiscal 2026?"
```

```powershell
.\.venv\Scripts\python.exe -m scripts.eval_answers
```

## Run the API

Ollama must be running. The API listens on this machine only, and starts the ingestion worker itself.

```powershell
.\.venv\Scripts\python.exe -m src.api
```

Then open http://127.0.0.1:8000 to upload PDFs and ask questions. Endpoints (listed at `/docs`): `GET /health`, `POST /documents`, `GET /documents`, `DELETE /documents/{id}`, `GET /documents/{id}/pages/{n}.png` and `POST /chat` (server-sent events).

## Browser tests

`python -m pytest` includes workflow tests in your installed Microsoft Edge, using stand-in models. To also run the real server and models (Ollama running, about a minute):

```powershell
$env:VERITY_E2E="1"; .\.venv\Scripts\python.exe -m pytest tests/test_e2e.py
```

## Configuration

Defaults work without a `.env` file. See [.env.example](.env.example) for the settings. Uploads, processed files, vectors and the database go to `C:\verity-data`, outside OneDrive.
