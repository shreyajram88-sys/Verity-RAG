# Verity RAG workflows

**Status:** these workflows specify the intended system. The workspace currently contains no application implementation.

## Document ingestion workflow

1. **Receive and validate.** The UI posts a PDF to `POST /documents/upload`. The API validates the file signature and type, configured size limit, readability and PDF structure. It assigns a stable `document_id`; duplicate policy and document deletion lifecycle will be set during implementation. Invalid files receive a clear 4xx response.
2. **Record lifecycle.** Create a document record with filename, upload time, processing state and warning list. The API responds with the ID/state. Processing errors are retained as visible document status instead of returning a false success.
3. **Extract per page.** Use PyMuPDF to inspect pages, text blocks, coordinates, page dimensions and embedded images. Use pdfplumber where its table extraction is appropriate. Preserve page number, extraction method, reading order when available, and extraction warnings. Parsing is adapter-based so results can be compared or a fallback selected.
4. **Handle scanned pages.** Identify pages with little/no usable text or an explicit scan heuristic. If Tesseract is installed and OCR enabled, render and OCR only those pages, retaining the fact that text came from OCR and its confidence where available. If OCR is unavailable or fails, mark the affected pages and continue only if useful evidence remains.
5. **Extract tables and visuals.** Store tables as structured rows/cells plus a readable Markdown representation; retain headers, row labels, units, periods, page and table reference. Save embedded figures to managed storage and record their page/reference. A configured vision model may generate a searchable description. Mark it as model-generated, link it to the image, and never conflate it with extracted document text.
6. **Normalize records.** Convert parser output into typed text, table, figure and heading/footnote records. Each has stable IDs and provenance: document, filename, page, element type, section, source reference and extraction method. Record empty pages, parser conflicts and partial failures.
7. **Chunk without losing meaning.** Split text by headings/sections and bounded size with configurable overlap. Keep heading context in each passage. Represent tables as intact compact tables where possible; for long tables, split by rows but repeat the column header, units and period on every chunk and retain row labels. Link figure descriptions and original images. Do not merge unrelated elements just to hit a token count.
8. **Index both retrieval channels.** Create vectors from the canonical searchable text using the configured embedding model and upsert to Qdrant with document/page/type/section/source metadata. Add the same canonical text and chunk IDs to BM25 with compatible tokenization. Store the original document/assets in the configured data directory. Update status to ready only after all required indexing work succeeds; expose partial indexing explicitly.
9. **Report outcome.** Return document ID, state, counts by record type and warnings. The document list endpoint surfaces the same status so the UI can show progress/errors. Re-indexing should replace or version that document's chunk IDs predictably to avoid stale vectors.

### Ingestion failure policy

- Reject malformed/non-PDF uploads early with a client error.
- Keep parser, OCR and indexing errors attached to the document and page/element when possible.
- Do not silently skip a failed page or imply full extraction. A document can be marked partial only when usable extracted content exists and the API/UI communicates that status.
- Avoid loading all pages/images into memory at once for large files; process pages incrementally and enforce upload/page limits through configuration.

## Question-answering workflow

1. **Accept request.** Streamlit sends the question and selected document IDs to `POST /chat`. Validate non-empty input and filters, establish request/correlation ID, and select SSE for streaming.
2. **Route explicitly.** A bounded classifier/ruleset labels the query as text fact, exact figure, table lookup, reporting-period comparison, chart/image, multi-source, or likely unsupported. Routing decisions and tools are logged in a traceable form. The router may request multiple retrieval passes but does not execute arbitrary model-generated code/tools.
3. **Retrieve candidates.** Encode the query and search Qdrant with document filters; separately retrieve BM25 matches. Each retriever returns chunk ID, rank/score and provenance. Configurable top-k values bound the work.
4. **Fuse and rerank.** Use RRF to merge ranks with configurable smoothing constant, then pass a bounded candidate list to the optional cross-encoder. Keep retriever ranks and reranker scores for diagnostics. If the reranker/model is unavailable, report configured fallback behavior in logs/metadata.
5. **Choose route-specific evidence.** Select a token-bounded evidence set with page/document/element references. Table questions prioritize structured table records. Comparisons find values for each requested period and verify units/labels before calculation. Calculate differences/percentages with deterministic Python only from validated values, and show the inputs and periods. Chart questions resolve the referenced image; if vision is not configured, say visual interpretation is unavailable. Multi-source questions retain citations for each claim.
6. **Check support.** If no sufficiently relevant evidence exists or expected fields are missing/conflicting, ask for clarification or abstain. Do not treat a model confidence alone as proof. Keep extraction warnings and source conflicts in the prompt context where relevant.
7. **Generate grounded answer.** Send the question, answer policy and selected evidence to the configured LLM provider. Require concise claims with source markers, preserve units/periods, distinguish quoted/extracted facts from inference, and describe uncertainty. Provider selection and model names come from settings/environment.
8. **Validate citations.** Parse citations and match every one to a selected source record; render the canonical filename/document ID, one-based page and table/figure reference from metadata. Reject or repair unsupported citation IDs; never let generated text invent pages or references. Citation validation does not itself guarantee that a claim is entailed, so answer evaluation remains necessary.
9. **Stream response.** FastAPI emits SSE events such as `token`, `sources`, then `complete`; structured failures use `error`. Streamlit renders answer text, source cards, page references and evidence previews, with loading/connection/error states. A client disconnect should cancel or safely finish request-scoped work where feasible.
10. **Record trace.** Record timing by stage, route, selected chunk IDs, model/config identifiers and errors without logging secrets or unnecessary document text. This trace supports debugging and latency evaluation.

## Independent evaluation workflow

Maintain a versioned dataset with question, reference answer, relevant chunk/document/page IDs, and optional answer facets. Use identical documents, questions and filters for all retrieval configurations.

### Retrieval track

Run each query through: (A) dense only; (B) dense + BM25 + RRF; (C) dense + BM25 + RRF + reranking. Measure Recall@k against relevant source IDs, optionally MRR/nDCG, and retrieval latency. Save per-query ranks and aggregate results with the configuration and dataset version. This track does not call the answer LLM.

### Answer track

Run generation against controlled retrieved contexts and score faithfulness, answer relevancy, context recall, context precision where supported, citation correctness and latency. Ragas may provide compatible metrics when its evaluator/model configuration is available. Keep raw responses and per-query scores. Missing labels or incompatible metrics are `unavailable`, never inferred or fabricated.

### Comparison and artifacts

Report retrieval and answer results in distinct CSV/JSON outputs so answer generation cannot mask retrieval regressions. Record model names/versions, retrieval parameters, reranker state, dataset version, run date, errors and missing metrics. Compare configurations on the same dataset, note stochastic generation settings, and avoid claiming broad quality from a small fixture.

## Local operational sequence

Once implementation reaches deployment, start Qdrant and application services using Docker Compose, wait for health checks, upload a sample PDF, confirm its processing state, ask a question, and inspect citations/evidence. Stop with Compose while retaining named data volumes. This document describes the intended verification sequence; it does not assert that Compose files or a running service currently exist.
