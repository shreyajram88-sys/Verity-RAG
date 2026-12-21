# Verity RAG: revised plan

**Date:** 21 December 2026. **Status:** proposed; no application code written under this plan.

Where this file disagrees with `architecture.md`, `workflow.md`, `decisions.md` or the original blueprint, this file is the newer proposal.

## 1. Rules that do not change

1. **$0 operating cost.** No paid APIs or billed cloud. Models run locally.
2. **No GitHub.** No remotes, pushes or Actions. Git is used locally only.
3. **Keep the existing `.venv`.** Replacing it needs a diagnosed blocker and your approval.
4. **Work with Windows protections, not against them** (section 3).

## 2. Current state

| Area | Finding |
|---|---|
| Built | Settings (`src/config.py`), empty packages, folders, docs |
| Not built | Ingestion, retrieval, reranking, agent, API, UI, evaluation, Docker |
| Tests | No test files; pytest not installed |
| Sample PDF | `data/sample_documents/infosys_annual_report.pdf` is absent |
| Python | 3.13.14, Microsoft Store build |
| Installed | Streamlit 1.66, PyMuPDF 1.28.2, pydantic, numpy, pandas, uvicorn |
| Hardware | i7-14650HX, 23.6 GB RAM, RTX 5060 Laptop (8 GB), 782 GB free |
| Ollama | 0.40.25 with `qwen3.5:4b` and `llama3.2:1b` |
| Missing tools | Docker, Tesseract |
| To fix | Config still defaults to OpenAI `gpt-4o-mini` |

## 3. Windows blocking unknown publishers

**Smart App Control is on and enforcing** on this machine. It blocks programs and DLLs that are neither signed nor recognised by Microsoft's reputation service. It offers no per-file exception. McAfee is also installed and can block files separately.

What was checked on 21 December 2026:

- `python.exe` and `ollama.exe` are signed.
- `pip.exe`, `streamlit.exe` and the sampled numpy and PyMuPDF extension files are unsigned.
- numpy, pandas, pyarrow, PyMuPDF, pydantic, Pillow, protobuf and Streamlit **still import**.
- No non-McAfee block events were found in the Code Integrity log.

So unsigned does not mean blocked, but any new package or version might be. This is the largest risk to the plan.

### Rules for this project

1. Run tools as `python -m <tool>`, not through `Scripts\<tool>.exe`:

   ```powershell
   .\.venv\Scripts\python.exe -m pip list
   ```

2. Write project scripts in Python, not `.ps1` or `.bat`.
3. Prefer releases that are at least a month or two old. Very new files have little reputation.
4. After every install, import each new package and check the Code Integrity log.
5. Do not download standalone unsigned `.exe` tools, and do not package the app as an `.exe`.
6. For browser tests, drive the installed Microsoft Edge, not a downloaded browser.

### If something is blocked, in this order

1. Try an older, widely used version of the same package.
2. Swap in an alternative library.
3. Run that component inside Docker or WSL2 (Linux binaries are outside Smart App Control).
4. Stop and tell you. This plan does not assume you turn Smart App Control off.

## 4. Technology

| Component | Choice | Reason | Windows risk |
|---|---|---|---|
| PDF parsing | Docling, in page batches | Reading order, layout and table structure in one tool | Medium to high: many native files |
| Page triage and checks | PyMuPDF (pinned 1.28.2) | Already imports; renders pages and checks table numbers | Low |
| Table fallback | pdfplumber, only if the benchmark needs it | Avoids an unused second parser | Low |
| OCR | RapidOCR (ONNX), scanned pages only | No separate Tesseract install | Medium |
| Charts | Crop, caption and nearby text tagged `interpreted=false`; optional local description | Figures never come from a generated description | Low |
| Chunking | Docling `HybridChunker`, sized to the embedder | Prevents silent truncation | Low |
| Embeddings | `bge-small-en-v1.5` via sentence-transformers | Upgrade only if evaluation shows a need | Medium: PyTorch DLLs |
| Sparse search | FastEmbed BM25 vectors inside Qdrant | One index to update and delete | Medium |
| Vector database | **Qdrant in Docker Desktop** | Runs as Linux, so Smart App Control does not apply to it | Depends on WSL2 |
| Vector fallback | Embedded `qdrant-client` | No server; see section 5 | Low |
| Metadata, jobs, table cells | SQLite (WAL) | Built into Python | Low |
| Ingestion worker | Separate Python process, SQLite job queue | No Celery or Redis | Low |
| Reranker | `bge-reranker-base` | GPU if it fits, otherwise CPU | Medium: PyTorch DLLs |
| LLM | Ollama `qwen3.5:4b`, thinking off, `num_ctx=8192`, `OLLAMA_NO_CLOUD=1` | Signed, installed, free | Low |
| API | FastAPI with SSE | Streaming and clear contracts | Low |
| UI | Plain HTML and JS served by FastAPI | No extra process or Node build | Low |
| Evaluation | Own metric functions with pytest | Deterministic, no paid judge | Low |
| Version control | Local Git | No remote | Low |

**Removed:** OpenAI, Unstructured, Marker, Ragas, TruLens, Streamlit (stays installed, unused).

**Change from the earlier recommendation:** the native `qdrant.exe` download is dropped, because Smart App Control is likely to block a standalone binary. Its signature was not checked.

**PyMuPDF licence:** it is AGPL. This matters if you distribute the app or host it for others.

## 5. Architecture

```mermaid
flowchart TD
    UI[Browser UI] -->|upload / ask / SSE| API[FastAPI on 127.0.0.1]
    API -->|validate, SHA-256 dedup| FILES[(Original PDFs)]
    API -->|enqueue| DB[(SQLite: documents, jobs, table cells)]
    DB --> W[Ingestion worker]
    W --> P[PyMuPDF triage]
    P --> D[Docling in page batches]
    P -. scanned pages .-> O[RapidOCR]
    D --> C[Chunk, normalise units and periods]
    O --> C
    C -->|dense + BM25, new version| Q[(Qdrant)]
    C --> DB
    API --> R[Rule-based router]
    R --> H[Hybrid search + RRF]
    Q --> H
    H --> RR[Rerank]
    RR --> G{Enough evidence?}
    G -- no --> AB[Abstain, show closest pages]
    G -- yes --> T[Table lookup / Python arithmetic]
    DB --> T
    T --> L[Ollama, one generation at a time]
    L --> V[Check each sentence: citation and numbers]
    V -->|checked sentences| API
```

### Design rules

- **Verify before sending.** Each sentence is checked before it is streamed. This catches unknown citations and unmatched numbers, not every wrong inference.
- **Financial context on every figure:** consolidated or standalone, IFRS or Ind AS, currency and unit, period. Indian digit grouping such as `1,62,990` is normalised.
- **Atomic updates.** Write a new document version, activate it in one SQLite transaction, then delete the old points.
- **Job states:** `queued → running → ready / partial / failed`, with heartbeat, resume and capped retries.
- **GPU.** One shared lock; chat takes priority between page batches.
- **Concurrency.** Generation is queued. A full queue returns HTTP 429.
- **Input safety.** Check file signature, size and page count; reject encrypted files; generate filenames; treat PDF text as data; render output as text.
- **Data location.** Database, vectors and uploads live outside OneDrive, for example `C:\verity-data`.
- **Embedded Qdrant fallback.** Only one process may open it, so the worker parses and embeds, and the API process does all writes. Not recommended above 20,000 chunks.

## 6. Phases

Numeric targets are proposals to revisit after the first baseline. Every phase ends with passing tests and a local commit.

### Phase 0: foundations and Windows trust check

**Work**
- Initialise local Git.
- Replace OpenAI defaults with Ollama settings.
- Install dependencies in small groups: test tools, then PyTorch (CUDA), then Docling and OCR, then retrieval, then API.
- After each group, import everything and check for blocks.
- Set up Docker Desktop and Qdrant, or choose the embedded fallback.
- Move runtime data outside OneDrive.
- Write a pinned lock file.

**Done when:** all packages import with no block events, CUDA is detected, `pip check` is clean, and Qdrant answers a health check.

**Tests:** config rejects non-local providers; import check; Qdrant round trip.

### Phase 1: golden set and evaluation harness

**Work**
- Add the Infosys report.
- Label about 60 questions: text, table cells, period comparisons, multi-page, unanswerable.
- Label by page plus expected value or quote, not by chunk ID.
- Implement Recall@k, MRR, NDCG, exact-cell, citation-page and abstention metrics.

**Done when:** at least 60 questions, at least 10 of them unanswerable.

**Tests:** metrics match hand-computed examples.

### Phase 2: ingestion

**Work**
- Benchmark Docling on 20 difficult pages.
- Full extraction with page batching, OCR where needed, table records and chunking.

**Done when:** every page is accounted for, at least 90% of sampled table cells are correct with headers and units, and memory stays bounded.

**Tests:** table, unit and number fixtures; scanned page; corrupt PDF; no chunk over the token limit.

### Phase 3: retrieval

**Work:** dense and BM25 indexing, RRF, reranking, document versioning.

**Done when:** Recall@10 is at least 0.90, with dense, hybrid and reranked results compared.

**Tests:** deduplication; re-index and delete leave no orphans.

### Phase 4: answers and verification

**Work:** question routing, table lookup and arithmetic, grounded generation, sentence checks, abstention.

**Done when:** no unknown citation IDs get through and abstention recall is at least 80%.

**Tests:** fabricated number and citation are caught; prompt-injection fixture.

### Phase 5: API and worker

**Work:** upload, document and chat endpoints; job queue; SSE; size limits; timeouts and retries.

**Done when:** upload returns in under 2 seconds, a killed worker resumes, and chat works during ingestion.

**Tests:** API contracts, restart, oversized file, full queue.

### Phase 6: user interface

**Work:** upload with progress, document selection, streamed chat, clickable citations showing the page.

**Done when:** the full workflow works in the browser.

**Tests:** end-to-end test in the installed Edge.

### Phase 7: hardening and release

**Work:** JSON logs with request IDs, stage timings, load test, backup and restore, a Python start script, documentation, optional Docker Compose.

**Done when:** 10 concurrent users cause no crashes, a restore reproduces results, and a clean start works from the written steps.

**Tests:** load, backup and restore, offline run.

## 7. Zero-cost evaluation

Retrieval, table cells, citation pages, abstention and latency are measured without any model judging them. A local Ollama judge for faithfulness is optional, reported separately, and checked against about 20 answers you label yourself, because a small model is a weak judge.

## 8. Before Phase 0 starts

| Item | Proposal | Who |
|---|---|---|
| Qdrant | Docker Desktop; embedded mode if Docker or WSL2 fails | You install Docker Desktop |
| UI | FastAPI with plain HTML and JS | Decided on your approval |
| Downloads | Several GB of packages and models into `.venv` | Needs your approval |
| Sample PDF | [Infosys Integrated Annual Report 2025–26](https://www.infosys.com/investors/reports-filings/annual-report/annual/documents/infosys-ar-26.pdf), saved as `data/sample_documents/infosys_annual_report.pdf` | You, or me with approval |
