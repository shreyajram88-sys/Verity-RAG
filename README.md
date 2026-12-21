# Verity RAG

A local, zero-cost question-answering application for financial and technical PDFs, with page citations.

**Current stage: Phase 0 (foundations) complete.** Ingestion, retrieval, answering, API, UI and evaluation are not built yet. The plan is in [docs/REVISED_PLAN.md](docs/REVISED_PLAN.md); it supersedes the older files in `docs/`.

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

## Configuration

Defaults work without a `.env` file. See [.env.example](.env.example) for the settings. Uploads, processed files, vectors and the database go to `C:\verity-data`, outside OneDrive.
