# Architecture decision log

This log records initial target decisions. Decisions may be revised with evidence during implementation.

## ADR-001: Modular monolith for the initial deployment

- **Status:** Accepted for initial implementation.
- **Decision:** Keep ingestion, retrieval, routing, API and evaluation in clearly separated Python modules, deployed initially as a small FastAPI service; use Streamlit as a separate UI process. Use Docker Compose to run these with Qdrant.
- **Reason:** This meets the required service boundaries while keeping setup, debugging, and resource needs manageable for a student development machine. A distributed task queue or microservices would add operational work before measured need.
- **Consequence:** Long local parser/model work must be bounded and moved off the async event loop. A queue can be added later if real processing duration/reliability requires it.

## ADR-002: Qdrant for persistent dense retrieval; BM25 as a separate sparse channel

- **Status:** Accepted for initial implementation.
- **Decision:** Store dense vectors and filterable source payloads in a persistent single-node Qdrant collection. Maintain BM25 over the same canonical chunk IDs/text, then combine ranked results with configurable RRF.
- **Reason:** Satisfies the required vector database and supports transparent hybrid retrieval without introducing a second search server.
- **Consequence:** The sparse index needs an explicit persistence/rebuild lifecycle and consistent tokenizer; that implementation detail will be finalized in Phase 6. The uploaded PDF/assets remain separately stored as source-of-truth files.

## ADR-003: Provenance-first typed document elements

- **Status:** Accepted for initial implementation.
- **Decision:** Normalize extracted text, tables, figures and generated figure descriptions into distinct records with document/page/element provenance. Preserve tables structurally and keep model-generated descriptions distinguishable from extracted facts.
- **Reason:** Citation correctness, table reasoning, and honest handling of multimodal limitations depend on preserving source identity through chunking and indexing.
- **Consequence:** Chunking and index payloads carry more metadata, and parser disagreement/partial extraction needs explicit warnings.

## ADR-004: Separate retrieval benchmarks from answer evaluation

- **Status:** Accepted for initial implementation.
- **Decision:** Keep retrieval Recall@k/latency experiments separate from answer faithfulness, relevancy, context and citation evaluation; run the three requested retrieval configurations over the same labeled corpus/questions.
- **Reason:** Answer generation can otherwise mask retrieval failures, and retrieval scores cannot establish factual answer quality.
- **Consequence:** The evaluation dataset must include source labels and reference answers where available; unavailable ground truth/metrics are reported explicitly.

## ADR-005: Use the Phase 2 requested `src/` package layout

- **Status:** Accepted for the current project structure.
- **Decision:** Place `config.py` and the `ingestion`, `retriever`, `agent`, `eval`, and `api` packages directly under `src/`, with `src/__init__.py` as the package root.
- **Reason:** The explicit Phase 2 structure requested these direct subpackages. This avoids adding an unrequested nesting layer while keeping the component boundaries modular.
- **Consequence:** Imports currently use `src.config` and sibling `src` packages. If packaging requirements later call for a named distribution package, migrate deliberately with coordinated import and test updates.
