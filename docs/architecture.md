# Verity RAG architecture

**Status:** target architecture. The current workspace has no application source yet; the modules below describe the planned implementation and are not claims about deployed functionality.

Verity RAG is a local-first, modular application for asking evidence-grounded questions about PDFs. Its processing path is:

> PDF upload → document ingestion → layout and table extraction → chart/image processing → structured chunking → dense embeddings + BM25 → Reciprocal Rank Fusion → cross-encoder reranking → agent routing → evidence-grounded LLM generation → streamed response with citations

The question path uses the same retrieval and evidence pipeline. Agent routing selects an explicit analysis path (for example, table lookup or deterministic comparison) after candidate retrieval and reranking; it does not grant an LLM unrestricted tool execution. Retrieval evaluation and answer evaluation are separate measurements.

## Design goals

- Preserve provenance from each answer back to document, page, and source element.
- Keep parser, embedding, reranker, LLM, and vision model choices configurable behind small interfaces.
- Start on a student development machine: one FastAPI process, one Streamlit process, local model inference where practical, and a single-node Qdrant service. Heavy work can run in a thread pool or a bounded background task; a separate distributed queue is not a starting requirement.
- Make failures visible: extraction warnings, missing model configuration, unsupported visual analysis, and insufficient evidence must be surfaced rather than hidden.
- Keep dependencies optional by capability where possible, particularly OCR and vision analysis.

## Components and technology choices

| Component | Responsibility | Initial technology / boundary |
|---|---|---|
| Streamlit UI | PDF upload, document selection, chat, streamed answer, citations, evidence preview and errors | Streamlit; calls FastAPI over HTTP/SSE |
| API | Validation, request-scoped errors, document/chat endpoints, SSE framing | FastAPI and Pydantic; thin routes delegate to services |
| Ingestion service | File validation, IDs, lifecycle state, parser orchestration | Python service layer; accept PDF only initially |
| PDF extraction adapters | Ordered text, page metadata, tables, images, OCR fallback | PyMuPDF for page/render/image work; pdfplumber for table-oriented extraction; Tesseract when configured for scanned pages. Compare extraction results and report uncertainty rather than assuming one parser fits every PDF. |
| Structured records | Common provenance-bearing representation for text, tables, figures and descriptions | Typed Python/Pydantic records; original extracted facts and generated descriptions carry distinct element/source types |
| Chunker | Section-aware text chunks and table-preserving records | Python module; token/character limits configurable. Keep table header, units, period and row label with values; do not blindly split rows from their headers. |
| Embedding adapter | Query and passage vectors | Sentence Transformers-compatible interface; default `BAAI/bge-small-en-v1.5`, configurable. CPU inference is supported as a practical baseline; model download and RAM use vary. |
| Vector store | Persistent dense search and metadata filtering | Qdrant, local Docker service with a persistent volume; one collection/vector configuration initially |
| Sparse index | Exact terms, identifiers and numeric strings | BM25 over the same canonical searchable chunk text used for indexing; persist/rebuild policy to be chosen during implementation |
| Hybrid retriever | Merge dense and sparse ranked candidates | Reciprocal Rank Fusion (RRF), configurable per-retriever limits, smoothing constant, final candidate count and document filters |
| Reranker | Improve ordering of a bounded candidate set | Cross-encoder adapter, default `BAAI/bge-reranker-base`; configurable and optional for memory-sensitive runs |
| Router and analysis tools | Choose a traceable question path | Deterministic routing first: factual, exact figure, table, period comparison, chart/image, multi-source, or insufficient evidence. Python arithmetic for validated numeric values; vision path only when configured. |
| Answer generation | Compose supported answer and citations | Provider adapter configured by environment/settings; generation receives only selected evidence and a citation map; validate citations against source records before emitting |
| Evaluation | Independently assess retrieval and answers | Fixed versioned question/evidence dataset; retrieval metrics and answer metrics written separately to CSV/JSON. Ragas metrics only when compatible with configured models/data. |
| Deployment | Reproducible local run | Docker Compose for API, UI and Qdrant; persistent Qdrant volume; health checks; secrets supplied through environment, never baked into images |

### Provenance record

Every extracted element and chunk should retain at least: `document_id`, original filename, page number (one-based), element type, stable element/chunk ID, section/heading when available, source reference (such as table or figure ID), extraction method, and relevant warnings. Tables should additionally preserve structured cells and a readable representation. Figure descriptions should be marked as model-generated and link to the retained image or its managed file reference.

Qdrant payloads carry filterable source metadata and the chunk text or a stable content reference. The answer's citations are rendered from this metadata, not composed from free-form model claims. Original uploads and extracted assets belong in a configurable local data directory during development; Qdrant stores vectors and payloads, not the sole authoritative copy of uploaded files.

## Data flow

1. Streamlit submits a PDF to `POST /documents/upload`; FastAPI checks extension, MIME/signature, size and basic readability, assigns an ID, and reports validation failures with useful status codes.
2. The ingestion service extracts page-level text/layout, tables and images. OCR is attempted only for pages that need it and only when the configured OCR tool is available. Per-page and per-element failures become ingestion warnings/errors.
3. Parsers map output into common typed records. Tables retain structure and context; images retain an asset reference. Optional vision output is a separately typed description and is never represented as directly extracted fact.
4. The chunker groups text by headings and boundaries, and emits table-aware chunks. Each chunk keeps provenance. The indexer embeds canonical searchable text, upserts vectors and metadata into Qdrant, and updates the sparse BM25 index using identical canonical text/tokenization conventions.
5. The user asks through `POST /chat`. Query classification selects a controlled route and any document filters. Dense and BM25 results are gathered, fused with RRF, then optionally reranked. Each stage can be traced and tuned.
6. The route invokes the relevant bounded analysis: inspect evidence, retrieve table rows, calculate from validated figures, or inspect a linked image through a configured vision adapter. Missing visual capability produces an explicit limitation.
7. The answer provider receives the question, instructions to abstain when unsupported, and selected evidence with IDs. A validator maps citations to retrieved source records and rejects unknown references. Contradictions and gaps are passed through to the answer.
8. FastAPI streams SSE events for answer text and validated sources, then a completion event; request failures use a structured error event. Streamlit renders tokens as they arrive and shows page/evidence references.
9. Evaluation runs offline against fixed questions and documents. Retrieval ranking is scored independently from generated answer quality so a strong answer cannot conceal poor retrieval (or vice versa).

## Backend module boundaries

Keep route handlers in `src/verity_rag/api/`; configuration and settings in `src/verity_rag/config.py`; parser adapters and ingestion orchestration in `src/verity_rag/ingestion/`; records and chunking in `src/verity_rag/documents/`; embedding, Qdrant, BM25, fusion and reranking in `src/verity_rag/retrieval/`; routing, deterministic tools, generation and citation checks in `src/verity_rag/agent/`; and evaluation runners/metrics in `src/verity_rag/evaluation/`. The Streamlit entry point lives in `frontend/`. These are proposed boundaries for Phase 2, not existing files.

Use protocols/interfaces at external model and storage boundaries, not a generic plugin framework. Inject settings and adapters into services so unit tests can use small local fixtures and mock providers. Avoid loading both embedding and reranker models until needed; expose a setting to disable reranking on low-memory machines.

## API contract outline

- `GET /health`: service readiness and dependency status (without leaking secrets).
- `POST /documents/upload`: multipart PDF upload; returns document ID, processing state and warnings.
- `GET /documents`: available document IDs, names and processing states; allow selection/filtering in the UI.
- `POST /chat`: question, selected document IDs and optional stream flag. Streaming uses `text/event-stream` with typed `token`, `sources`, `complete`, and `error` events. Non-streaming may return the same answer/source structure as JSON if useful to clients.

Pydantic schemas define inputs and outputs. Long synchronous parser/model work must not run directly on the event loop: use FastAPI's thread pool for bounded local work initially, with a persisted job queue considered only if measured processing time and reliability needs justify it.

## Evaluation separation

**Retrieval evaluation** uses query-to-relevant-chunk/page labels and records Recall@k (and optionally MRR/nDCG), retrieval latency, and whether the expected source is present. Compare dense-only, dense+BM25+RRF, and dense+BM25+RRF+reranker on the same corpus and queries.

**Answer evaluation** uses the retrieved contexts and reference answers to report faithfulness, answer relevancy, context recall, context precision where supported, citation correctness, and end-to-end latency. Ragas is an optional evaluator, not a source of ground truth. Missing references or unsupported metrics are reported as unavailable; scores are never fabricated. Store raw per-question outputs and aggregate results in CSV/JSON, with model/configuration and dataset version recorded.

## Configuration and operations

Use a validated settings object backed by environment variables and a documented `.env.example`. Include model/provider names, Qdrant URL and collection, data directory, upload limits, OCR/vision toggles, retrieval limits, RRF constant, reranker toggle/model, and generation settings. Do not commit `.env` or API credentials. Docker Compose should expose only development ports, health-check Qdrant/API, and mount persistent Qdrant and application data volumes. Local model weights can consume substantial disk and RAM; keep models configurable and allow CPU/smaller-model operation.

## Known constraints

PDF extraction quality depends on source structure, OCR, language and parser support. Complex tables and charts require inspection and evaluation; extracted output may need correction. Local model latency and memory use vary widely. A chart description is not equivalent to verified numeric chart data. Citations can only be as precise as parser provenance. These limits should be visible to users and reflected in the evaluation dataset.
