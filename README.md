# Verity RAG

Verity RAG is a planned hybrid multimodal retrieval-augmented question-answering application for financial, technical, research, legal, and other PDF documents.

**Current stage: Phase 2 — project structure and configuration.** The repository has target architecture documentation and a validated settings foundation. PDF ingestion, retrieval, agent workflows, API endpoints, UI, evaluation, and deployment are not implemented yet. The structure does not contain fake implementations of those components.

## Architecture

The target path is PDF upload → layout/table/image extraction → structured chunks → dense embeddings and BM25 → Reciprocal Rank Fusion → cross-encoder reranking → controlled routing → evidence-grounded answer generation → streamed citations. The design uses FastAPI, Streamlit, and Qdrant. Retrieval quality and answer quality are evaluated separately.

Read [architecture](docs/architecture.md), [diagram](docs/architecture_diagram.mmd), [workflow](docs/workflow.md), and [decisions](docs/decisions.md) for details and limitations. These describe the intended system, not completed behavior.

## Technology and dependencies

- Verified existing environment: Python 3.13.14 in `.venv` (see `PROJECT_STATUS.md`). Python 3.12 is the more conservative target for the future Windows PyTorch model stack.
- Phase 2 dependencies only: `pydantic-settings` and `python-dotenv`.
- Planned later: FastAPI, Streamlit, PyMuPDF, pdfplumber, Qdrant client, sentence-transformers, BM25, cross-encoder, optional OCR/vision, and Ragas. They are not installed or declared as Phase 2 requirements yet.

## Project structure

```text
.
├── src/
│   ├── __init__.py
│   ├── config.py
│   ├── agent/       # Phase 8–9
│   ├── api/         # Phase 10
│   ├── eval/        # Phase 12
│   ├── ingestion/   # Phase 3–4
│   └── retriever/   # Phase 5–7
├── frontend/        # Phase 11
├── tests/
├── data/
│   ├── sample_documents/
│   ├── uploads/
│   └── processed/
├── evaluation/results/
├── docs/
├── .env.example
├── requirements.txt
└── PROJECT_STATUS.md
```

Runtime directories contain only `.gitkeep` markers; no sample PDFs are assumed. `.gitignore` excludes `.env`, virtual environments, caches, private uploaded/processed documents, generated indexes, and generated evaluation results.

## Local setup

From the project root in PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
python --version
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

The settings module is available as `src.config.Settings` or `src.config.get_settings()`. Settings read environment variables (which take precedence) and `.env`; relative paths resolve from the repository root. Loading settings does not create directories or connect to services. Do not commit `.env` or place credentials in source files.

## Configuration

| Environment variable | Purpose | Example |
|---|---|---|
| `LLM_PROVIDER` | Future answer provider | `openai` |
| `LLM_MODEL` | Future answer model | `gpt-4o-mini` |
| `EMBEDDING_MODEL` | Dense embedding model | `BAAI/bge-small-en-v1.5` |
| `RERANKER_MODEL` | Cross-encoder model | `BAAI/bge-reranker-base` |
| `QDRANT_URL` | Qdrant URL | `http://localhost:6333` |
| `DATA_DIR` | Data root | `data` |
| `SAMPLE_DOCUMENTS_DIR` | Optional sample PDF directory | `data/sample_documents` |
| `UPLOADS_DIR` | Private uploads | `data/uploads` |
| `PROCESSED_DIR` | Processed local data | `data/processed` |
| `EVALUATION_DIR` | Evaluation dataset root | `evaluation` |
| `EVALUATION_RESULTS_DIR` | Generated result directory | `evaluation/results` |

Copy `.env.example` and edit values as needed. Provider credentials are not included in the example and are not required for Phase 2.

## Running and evaluation

No backend, frontend, test suite, evaluation runner, or Docker Compose file is implemented yet, so there are no application run commands at this phase. Commands will be added and verified in the corresponding phases. The planned API includes health, document upload/listing, and streaming chat. The planned UI supports PDF upload, document selection, streamed answers, and evidence citations.

Future retrieval comparisons will use the same labeled documents and queries for dense-only, dense+BM25+RRF, and dense+BM25+RRF+reranking. Retrieval metrics (such as Recall@k) will be recorded separately from answer metrics (faithfulness, relevancy, context measures, citation correctness, and latency). Missing ground truth or unsupported metrics will be reported as unavailable.

Example future questions:

- “What was reported revenue in FY2024, and which page supports it?”
- “Compare operating income across the two reporting periods shown in this table.”
- “What trend does the chart on the cited page show?”

## Limitations and troubleshooting

PDF extraction quality depends on layout, scan quality, and parser/model support. Chart analysis requires a configured vision component. Local model latency, memory requirements, and evaluation quality have not yet been measured. Source references do not by themselves prove that an answer claim is supported.

- If PowerShell blocks activation, run the interpreter directly: `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.
- `QDRANT_URL` must be an absolute `http://` or `https://` URL.
- Confirm the active interpreter with `python --version` and pip with `python -m pip --version`.
- Check `PROJECT_STATUS.md` for phase state and verified environment results.

## Future work

Implement PDF extraction and OCR; provenance-aware records and chunking; dense/Qdrant and BM25/RRF retrieval; reranking; controlled routing and grounded generation; API/SSE; Streamlit; separate evaluation pipelines; tests; and Compose deployment. Tune these against real labeled documents and measured resource constraints.
