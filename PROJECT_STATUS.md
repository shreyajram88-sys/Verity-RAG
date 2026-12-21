# Project status

## Current position

- Phase 1 — workspace/environment inspection: **complete**.
- Architecture documentation request: **complete** (target design documented; no application code implemented).
- Phase 2 — project structure and configuration: **complete**.
- Next incomplete development phase: **Phase 3 — PDF text, layout, table, image, and OCR extraction**.

## Workspace findings

- Existing project content at initial inspection was `.venv/`; no application source, documentation, dependency manifest, or Docker files existed at that point.
- The existing `.venv` is based on Microsoft Store Python 3.13.14. Initial access-denied errors came from the workspace sandbox restricting execution/access to the protected `WindowsApps` installation path. The interpreter and venv ran successfully when commands were permitted outside that sandbox.
- Verified `.venv\Scripts\python.exe`: Python 3.13.14, expected venv `sys.prefix`, distinct `sys.base_prefix`, and `venv_active: True`.
- Verified pip 26.1.2 from `.venv\Lib\site-packages\pip` and captured the installed package inventory. Existing packages include Streamlit 1.66.0 and PyMuPDF 1.28.2.
- During Phase 1, no dependencies were installed or changed; only Python and pip were needed then.
- Phase 2 added only `pydantic-settings` and `python-dotenv` as direct dependencies. Their Pydantic/transitive requirements were installed into the existing `.venv`; no application, model, retrieval, OCR, UI, or evaluation stack was installed.
- Recommended baseline for the eventual Windows ML application: Python 3.12, because current official PyTorch Windows installation guidance lists support through Python 3.12. Python 3.13 works for this existing environment, but is a less conservative choice for the planned PyTorch-backed embedding/reranking stack. The installed 3.13 venv is retained; no Python 3.12 interpreter was found in the checked standard install locations.

## Changes in this work

- Added `docs/architecture.md`, `docs/architecture_diagram.mmd`, and `docs/workflow.md` as a planned architecture, not an implementation claim.
- Added `docs/decisions.md` to record the significant initial architecture decisions.
- Added this `PROJECT_STATUS.md` and updated it after environment verification.
- No architecture documentation was modified during environment diagnosis.

## Phase 2 changes

- Created the requested `src/` packages (`ingestion`, `retriever`, `agent`, `eval`, `api`), `frontend/`, `tests/`, `data/` subdirectories, and `evaluation/results/`. Added Python package initializers and `.gitkeep` markers for empty data/result directories.
- Added `src/config.py` with Pydantic Settings loaded from environment variables or `.env`. It configures provider/model IDs, embedding/reranker models, Qdrant URL, and data/evaluation paths; validates non-blank model/provider names and absolute HTTP(S) Qdrant URLs; resolves relative paths from the repository root without creating directories.
- Added `requirements.txt` with only the two Phase 2 direct dependencies; added `.env.example`, `.gitignore`, and an implementation-stage-aware `README.md`.
- Recorded the required direct `src/` package layout in `docs/decisions.md` as ADR-005; the existing `docs/architecture.md` was preserved.
- Preserved `.venv` and all existing architecture documentation. Did not create sample PDFs or placeholder implementations for future phases.

## Verification

- Inspected the project root and `.venv/pyvenv.cfg` before making changes.
- The initial sandboxed interpreter invocation failed with “Access is denied” while accessing the protected WindowsApps runtime.
- With access permitted, `.venv\Scripts\python.exe --version` returned `Python 3.13.14`.
- `.venv\Scripts\python.exe -c ...` returned the expected venv executable and prefixes, with `venv_active: True`.
- `.venv\Scripts\python.exe -m pip --version` returned `pip 26.1.2`.
- `.venv\Scripts\python.exe -m pip list --format=columns` completed and showed the installed package inventory.
- No feature-level application tests were run; Phase 2 contains settings/configuration only, with no ingestion, retrieval, API, UI, or evaluation implementation.
- Installed Phase 2 requirements in the existing `.venv`; `pip show` confirmed `pydantic-settings 2.16.2` and `python-dotenv 1.2.4`.
- `pip check` returned `No broken requirements found.`
- `compileall -q src frontend tests` completed successfully.
- A Python smoke check verified defaults, environment-variable override, project-root-relative paths, and rejection of an invalid Qdrant URL.
- A structure/configuration check verified all 17 required files, loading the example `.env` values, and the configured ignore patterns.
- The workspace has no `.git` directory, so Git's `check-ignore` command was unavailable; ignore coverage was checked directly against `.gitignore` patterns.

## Unresolved

- The `.venv` uses Python 3.13.14 rather than the recommended conservative Python 3.12 baseline for the planned Windows PyTorch path. Reassess before adding ML dependencies; if Python 3.12 is installed later, create a side-by-side environment rather than deleting or overwriting `.venv` without approval.
- Future application components remain unimplemented.

## Next steps

1. Phase 3: implement PDF text, layout, table, image, and OCR extraction using the architecture in `docs/architecture.md`.
