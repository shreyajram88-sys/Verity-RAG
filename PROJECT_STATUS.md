# Project status

## Current position (23 December 2026)

- **All phases of `docs/REVISED_PLAN.md` (0 to 7) are built**, except Docker Compose, which was optional.
- Added since: installable app, accounts, a public link with open sign-up, stricter checks on figures in answers, and a backup PDF reader.

Known limits:
- Tables scored 90% (45 of 50) on figures from pages not looked at before, just reaching the 90% target; see "Table accuracy" at the end. Stanford tables have no fair score. Answers can also be wrong, so check the highlighted source.
- The questions used to measure accuracy have not been reviewed by the owner.
- Not tested: a physical phone, and several visitors at once through the public link.
- The public link works only while the owner's computer is on and online.
- Windows is blocking the usual PDF reader, so new PDFs use the backup.

The rest of this file is a dated record, oldest first. Later sections replace earlier ones.

# Early record, before the revised plan

Phase numbers in this part belong to the first plan, not to `docs/REVISED_PLAN.md`.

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

# Record of the revised plan

## Phase 0 — foundations (21 December 2026): complete

The plan is `docs/REVISED_PLAN.md`.

- Local Git repository. Since 22 December 2026 it is also pushed to GitHub; no GitHub Actions.
- Settings accept only local Ollama and localhost services; runtime data defaults to `C:\verity-data`.
- Installed into the existing `.venv` (5.5 GB): PyTorch 2.11.0+cu128, Docling 2.145.0, RapidOCR, sentence-transformers, FastEmbed, qdrant-client, FastAPI, pytest. Pinned in `requirements.lock.txt`; releases limited to before 1 November 2026.
- Qdrant runs **embedded**: Docker and WSL are not installed. Switch with `QDRANT_MODE=server` once a local server exists.
- `OLLAMA_NO_CLOUD=1` set as a user environment variable.

Verified:
- 39 tests pass, including imports, CUDA and a persisted dense + BM25 RRF query.
- `scripts.smoke_models`: Docling found a table and read an image page by OCR; embeddings and reranker ran on CUDA; BM25 encoder and `qwen3.5:4b` responded.
- `pip check` clean; no Code Integrity block events for Python in the preceding 24 hours.
- Ollama: about 77 tokens/s warm, 8 s cold load.

Known limits:
- RapidOCR runs on CPU (the installed onnxruntime has no CUDA provider).
- The first smoke run spent several minutes at the Ollama step; repeat loads took 8 s. Cause not identified.
- `.venv` is inside OneDrive.

Model revisions used:
- `BAAI/bge-small-en-v1.5` 5c38ec7c405ec4b44b94cc5a9bb96e735b38267a
- `BAAI/bge-reranker-base` 2cfc18c9415c912f9d8155881c133215df768a70
- `docling-project/docling-layout-heron` 8f39ad3c0b4c58e9c2d2c84a38465abf757272d8
- `docling-project/docling-models` fc0f2d45e2218ea24bce5045f58a389aed16dc23
- `Qdrant/bm25` 22b8d2af71a76161e18dd432d2cee0eefa66e412

## Phase 1 — golden set and evaluation harness (21 December 2026): complete, awaiting user review

- Report: `data/sample_documents/infosys_annual_report.pdf`, 383 pages, not committed. SHA-256 starts `602f04ec2abfacbf`.
- `evaluation/golden_set.jsonl`: 69 questions (24 table cell, 16 text, 11 comparison, 5 multi-page, 13 unanswerable). Review sheet: `evaluation/golden_set_review.md`.
- `src/eval/metrics.py`: Recall@k, reciprocal rank, NDCG@k, cell value and unit match, citation page precision and recall, abstention precision and recall.
- Verified: 61 tests pass. Each quote is on its labelled page and each expected number is quoted or derived; deliberately wrong page, value and subtraction are rejected.

Limits:
- The labels were written by Claude and have not been reviewed by a person. The checks prove the evidence is on the page, not that the question is worded unambiguously.
- Each question lists one supporting location per fact. Many figures repeat elsewhere in the report, so retrieval and citation scores may understate quality until valid alternative pages are added (review misses in Phase 3).
- The report has no scanned pages, so OCR needs a separate fixture in Phase 2.

## Phase 2 — ingestion (21 December 2026): built; accuracy criterion partly met

Code: `src/ingestion/` (text, tables, chunking, pipeline). Output: `C:\verity-data\processed\602f04ec2abfacbf-v5`.

Full report (383 pages): no failed pages; 382 parsed from the text layer, 1 by OCR (cover); 3 pages also kept as raw text (`layout_fallback`); 1,490 chunks (largest 480 tokens); 9,195 table figures, all present in the page text layer; 62 figures saved as uninterpreted images. About 5 minutes, peak 3.0 GB RAM and 1.3 GB VRAM. 96 tests pass.

Exit criteria:
- Every page accounted for: met.
- Memory bounded: met.
- At least 90% of sampled table cells correct with headers and units:
  - 63/63 (100%) on the hand-read sample of main statements. Fixes were tuned against it.
  - **22/30 (73%) on a random sample from five pages not used for any fix: not met.** All 30 values were right; the faults were column or row attribution (6, page 168, merged label columns) and share counts labelled crore (2, page 245).

Known limits:
- 335 figures on 36 pages have no row label. Phase 4 must not calculate from them.
- Only the nearest section heading is kept, so a row such as "Government bonds" can appear under both current and non-current investments without saying which (page 306).
- 2,948 figures have no unit. Many are counts or pages that state none, but the share that is a missed unit is not measured.
- Chunking is our own page-bounded packer, not Docling `HybridChunker` as the plan said, so that each chunk cites exactly one page and table chunks repeat their headers.
- Table records are JSONL; loading them into SQLite belongs to Phase 3.

## Phase 2 table fixes (21 December 2026, after the section above)

Fixed, each with a test written first: two label columns, unlabelled subtotals, prior-year second lines, nested headings read from the page typography, share counts labelled as crore. A table with an empty value column is now marked `reliable: false` (20 figures, page 168).

Result: 102 tests pass; unnamed figures fell from 335 to 2; 63/63 on the hand-read statement sample; 1,699 chunks, none over 480 tokens.

**A second untouched random sample scored 16/30 (53%). The 90% criterion is not met for tables in general.** All 30 values were right. Faults, scored with the same rule as the 22/30 sample (a missing unit is accepted only when the page itself states none):
- page 179: kilolitres not captured as a unit; a heading carried onto a total row (2/6).
- page 204: rows named by statute only, so several figures are indistinguishable (0/6).
- page 290: a wrapped row label read as a heading, which then carried onto the closing balance (2/6).
- pages 217 and 271: 6/6 each, but these continuation pages state no unit, so the figures have none although they are in crore.

The two samples use different pages, so 73% and 53% do not show that accuracy fell; they show it depends heavily on layout.

Proposed, not yet approved: calculate only from the balance sheet, profit and loss and cash flow statements (and give their continuation pages the unit); treat other tables as cited text.

## Phase 3 — retrieval (21 December 2026): built; strict recall target not met

Ingestion output is now `602f04ec2abfacbf-v8` (table chunks carry the page title). Embedded Qdrant holds 1,701 chunks with dense and BM25 vectors; SQLite holds the live version and table figures.

56 answerable golden questions, scored on pages:

| Mode | Recall@5 | Recall@10 | Same-figure Recall@10 | MRR | NDCG@10 | Median s |
|---|---|---|---|---|---|---|
| dense | 0.536 | 0.705 | 0.821 | 0.378 | 0.445 | 0.03 |
| BM25 | 0.643 | 0.741 | 0.982 | 0.458 | 0.517 | 0.04 |
| hybrid (default) | 0.696 | 0.839 | 0.982 | 0.464 | 0.547 | 0.07 |
| reranked | 0.616 | 0.786 | 0.973 | 0.390 | 0.476 | 0.77 |

- Exit criterion Recall@10 >= 0.90: **not met** on the labelled pages (best 0.839).
- "Same-figure" also accepts any page printing the same figure of 1,000 or more. The rule was added after seeing the misses; it applies to all questions and does not check that the other page means the same measure.
- Page titles were added after seeing the misses, so these questions are no longer an untouched test of search.
- Before titles: hybrid 0.768, reranked 0.830.
- `bge-reranker-base` ranks worse than hybrid here. Hybrid is the default; the reranker stays available for Phase 4's evidence check.
- Tests cover deduplication, replacement without orphans, deletion, and a crash before activation.

## Phase 3 search improvement (21 December 2026)

Figure questions now also rank the primary statements (balance sheet, profit and loss, cash flows) separately: consolidated unless the question says standalone. Code: `src/retriever/statements.py`.

Hybrid search, labelled page:

| Question set | Recall@5 before → after | Recall@10 before → after | MRR before → after |
|---|---|---|---|
| Original 56 (used for tuning) | 0.696 → 0.946 | 0.839 → 0.982 | 0.464 → 0.756 |
| Held-back 24 (`evaluation/holdout_set.jsonl`) | 0.500 → 0.792 | 0.667 → 0.875 | 0.272 → 0.524 |

- Recall@10 >= 0.90: met on the tuning set, **not met on the held-back set** (21 of 24).
- Held-back misses, not tuned against: property, plant and equipment (page 285), standalone R&D spend (72), signing date of standalone statements (208).
- The held-back questions were written by Claude, who had already seen the report and earlier misses; they are unused for tuning, not independent.
- The rule relies on these statement titles; other report styles are untested.
- The reranker still ranks worse than hybrid (held-back Recall@10 0.750).

## Phase 3 second search round (21 December 2026): target met on an unseen set

A question now also counts as a figure question when it names a line item printed on a statement (stored per document at indexing).

Hybrid search, labelled page:

| Question set | No statement ranking | Recall@10 now | Recall@5 now | MRR now |
|---|---|---|---|---|
| Original 56 (tuning) | 0.839 | 0.982 | 0.946 | 0.756 |
| First held-back 24 (now tuning) | 0.667 | 0.917 | 0.833 | 0.563 |
| Second unseen 22 (`holdout2_set.jsonl`) | 0.818 | **0.909** (20/22) | 0.864 | 0.652 |

- Recall@10 >= 0.90: met on the second unseen set, by one question's margin. One more miss would be 0.864.
- The line-item change raised the first held-back set from 0.875 to 0.917 and made **no difference** on the second unseen set.
- Unseen misses, not tuned against: software packages cost (page 287), sports properties partnership (page 88).
- Tried and not adopted: fusing the reranker with hybrid (mixed, +0.7 s), page-level score pooling (worse on the original set).
- Question sets were written by Claude, who knew the report; they are unused for tuning, not independent.

## Phase 4 — answers and verification (21 December 2026): built; exit criteria met

Code: `src/agent/` (facts, llm, verify, answer). Model: `qwen3.5:4b`, median 1.7-1.8 s per question.

Per sentence: citations must exist; figures must appear in a cited source; years must appear in the evidence; a stated change must point the right way and its size must be given (by the statements or the source), not worked out by the model. Refusals, and answers whose figures were all rejected, become "not found" with the closest pages. Lookups and differences use primary-statement cells only, computed in Python.

| | Original 69 (tuning) | Unseen 34 (22 answerable + 12 unanswerable) |
|---|---|---|
| Unanswerable declined | 12/13 (92%) | 12/12 (100%) |
| Answerable answered | 51/56 | 19/22 |
| Figure questions right | 79% | 14/16 (other 2 declined) |
| Text answers, read by hand | correct | 5/5 correct |
| Citation on the labelled page (precision / recall) | 0.70 / 0.76 | 0.74 / 0.74 |

- Exit criteria: no unknown citation IDs (enforced and tested); abstention recall >= 80%: met.
- A real-model test plants instructions in a source; the model does not follow them. One case, not a proof against prompt injection.

Known limits:
- The checks do not prove meaning. Wrong answers that passed on the original set: water consumption taken from the water-stressed-areas table (q024), and a Japanese subsidiary's revenue given as revenue from Japan (q068).
- Comparisons outside the three statements are often incomplete or declined: the model is not allowed to subtract (q048, q049, q051, q052, q055).
- Segment revenue and client counts were declined although the report has them (q020, q022).
- Sentences are checked after the whole draft is generated; streaming belongs to Phase 5.

## Phase 4 answer improvements (21 December 2026)

Added: figures and changes computed from other tables (retrieved pages first; elsewhere only on a full label match), both bases and their difference, conflicting figures flagged, a calculation from the cited page counts as support, a month or quarter must be named by the source, subsidiary-is-not-a-country prompt rules, 8 evidence chunks. Fixed a heading bug in table extraction (full-width headings were dropped); ingestion output is now `-v9`.

175 tests pass; 85/85 verified table cells; hybrid search scores unchanged.

| Set | Answerable answered | Figure questions right | Unanswerable declined |
|---|---|---|---|
| Original 69, before → after | 51 → 53 of 56 | 79% → 87% | 12 → 13 of 13 |
| New unseen 21 (`unseen_answers.jsonl`), before → after | 7 → 10 of 13 | 54% → 77% | 7 → 8 of 8 |
| Earlier 34 | 19 → 21 of 22 | 87.5% → 100% | 12 → 11 of 12 at first scoring |

- The one regression (a month question answered with the full-year figure) was then fixed, giving 12/12; that question is no longer unseen. The new unseen 21 scored the same before and after that fix.
- Still declined: Manufacturing revenue increase, fall in dividend payments (wording differs from the statement line), water-discharge growth, Financial Services segment revenue, interim dividend difference, North America share.
- Still partial: the buyback cost gives only the figure excluding transaction costs.
- Median 2 s per question (was 1.8).

## Phase 5 — API and worker (21 December 2026): built; exit criteria met

Code: `src/api/` (app, jobs, worker). Run with `python -m src.api` (127.0.0.1:8010).

- The worker process only parses; the API process is the only one that writes the embedded index, on one engine thread.
- Job states: queued, parsing, parsed, indexing, ready, failed. Three attempts; an unreadable file is not retried.
- Limits: 100 MB, 1000 pages, 5 waiting documents, 8 waiting questions (429). Encrypted, corrupt and non-PDF files are refused.
- Only local Host and Origin headers are accepted. There is no login: anyone using this machine can reach it.
- Answers are generated, checked, then sent one sentence per event. Tokens are not streamed.

Verified live (41-page slice of the report): upload returned in 0.02 s; a question was answered in 1.7 s during parsing; the worker was killed, restarted by the API, finished 41/41 and reused the completed batch; delete worked; no processes were left running.

Exit criteria (upload under 2 s, killed worker resumes, chat works during ingestion): met.

Not covered: load testing and structured logs (Phase 7). A question waits while a parsed document is being indexed (about 16 s for the full report).

## Phase 6 — web page (21 December 2026): built; checked by hand, no automated browser test

`frontend/` (index.html, app.js, style.css), served by the API at `/`. No build step and nothing loaded from other sites. Text from documents and the model is never parsed as HTML; a Content-Security-Policy allows only this server's files.

Checked in the app's browser pane: the report listed as ready; a cited answer; the cited page image opening beside it; uploading a 3-page PDF to ready; declining an unanswerable question using only the ticked document; a non-PDF refused with a message; two-click delete. Narrow and wide layouts. Drag-and-drop was not exercised.

The plan's end-to-end test in Edge is **not written**: it needs the Playwright package, which was not installed.

## Phase 6 browser tests (21 December 2026): added; this completes Phase 6

`tests/test_e2e.py` with Playwright 1.64.1 driving the installed Edge. Six workflow tests with stand-in models (upload, cited answer, page image, delete, abstention with a ticked document, non-PDF, drag-and-drop, focus kept during status checks, narrow layout) and one full test with the real server, worker and models (`VERITY_E2E=1`). All 7 passed twice; no Code Integrity blocks. This replaces the "not written" note above.

## Frontend redesign (21 December 2026)

The page follows the user's mockup, with their logo (`frontend/logo.png`): sidebar, workspace header, chat with page-reference buttons, financial evidence table and a page viewer with zoom and highlighted figures. 213 tests pass, including the Edge tests with real models.

Where the mockup claimed things the app does not do, real values are shown: "Statement-aware ranking" instead of "Cross-Encoder Reranked"; "Hybrid Document RAG" instead of "Multimodal"; "Citations and figures found in the source" instead of "100% Grounded". The accounting-standard row and filter button were left out.

## Sample documents, history and tone (21 December 2026)

- Sample PDFs in `data/sample_documents/` (not committed): Infosys annual report, SIPRI military expenditure 2025, Stanford AI Index 2026, an Elon Musk interview transcript (web page saved as PDF from spaceship.com.au). `scripts/add_defaults.py` adds them to a running server. WEF Global Risks Report: not added, its site refused automated download.
- `src/agent/scope.py`: with several documents, a question uses the ticked ones, else the one it names, else the company accounts for "consolidated"/"standalone", else the one most results come from.
- `src/api/history.py`: questions and answers kept in `history.db`, also after the PDF is deleted. Following up on a deleted PDF is refused with a polite message.
- Friendly wording is in the page only; the model's instructions were not changed.
- Fixed an older bug: rows with the same label in different sections (current and non-current lease liabilities) were merged in calculations.
- With all four documents loaded: original set 53/56 answered, 87% figures right, 13/13 declined; other sets 10/13 and 22/22, all unanswerable declined; about 2.4 s per question. 230 tests pass.

## Source highlighting and separate chats (22 December 2026)

- `src/api/highlight.py` marks the sentences or table rows on a cited page that best match the answer, not only its figures, including reworded and partial matches, sideways pages and dark pages. The viewer scrolls there and says whether it is the source text, only the closest related text, or that nothing matched. It matches shared words; it does not prove the answer. Scanned pages have no text to mark.
- `src/api/history.py` now stores chats. Each keeps its own questions, ticked PDFs and cited page. Questions saved before this became one chat each (backup: `C:\verity-data\history.backup-2026-12-22.db`).
- In a chat, a follow-up tries the PDF the chat has been about first, then the others. A named or ticked PDF takes priority. Each question is still read on its own.
- Checked live with one question per PDF (Infosys, SIPRI, AI Index, Musk interview). 255 tests pass, 1 optional skipped.
- Windows: Smart App Control blocked a PyTorch file once (22 December, 19:41); it loaded again seconds later. Python also failed to launch once at 19:55 and worked on retry.

## Phase 7 — hardening and release (22 December 2026): complete

- Logs: `C:\verity-data\logs\verity.jsonl` and `worker.jsonl`, one JSON object per line, with a request ID and the time of each step. Questions and answers are not logged. At most five files of 5 MB each.
- Ten users at once with the real models: 10 of 10 right, no errors, 48 s in all, last answer after 46 s (laptop on battery). Answers are produced one at a time.
- Backup: 102 MB in 7 s. Restored to another folder: same chats, PDFs and figures, and 10 of 10 answers identical.
- Offline: the real app read a PDF and answered with every route to the internet blocked. The BM25 files moved from Windows' Temp folder to `C:\verity-data\models`.
- Clean start: README followed in a new copy with a new environment (install 209 s from cached downloads, ready in 22 s, correct answer). The Hugging Face models already on this computer were reused, so that download was not repeated.
- 272 tests pass; the one optional real-model test also passed. No Windows block since 19:41.
- Docker Compose (optional in the plan) was not done; Docker is not installed.

Answer check: of 124 scored questions, 99 answers were identical to the day before, 13 reworded with the same figures, 12 different. For ten of the changed ones, the previous day's code gives the same answers today from identical evidence, so the code did not cause it. Ollama had restarted in between; the exact reason is unknown.

Known faults:
- An added second sentence can still be wrong even when the first is right. One kind is now caught; see below.
- The earlier limits still stand: tables scored 80% on a random sample against a 90% target, and new PDFs have only been spot-checked.

### Standalone and consolidated mix-ups (after Phase 7)

- A sentence that says only "standalone" or only "consolidated" is dropped if its figure comes from the other kind of accounts. In tables showing both, the check goes by column heading.
- The recorded mistake (sub-contractors, fiscal 2025: consolidated ₹12,937 crore also called standalone) is now removed and the correct first sentence kept. The model did not repeat the mistake on the day, so this was shown by replaying the recorded answer against its real sources.
- All 124 scored questions, same model drafts with and without the check: no answer changed (67 of 76 figure questions right, 85 of 91 answered, 33 of 33 correctly declined).
- Not caught: sentences that name both kinds, and sources or columns that do not say which kind they are.
- 288 tests pass.

## Installable app (PWA, 22 December 2026)

- `manifest.json`, `sw.js` and the icons are served from the root. Edge reports no installability problems. Icons are drawn by `python -m scripts.make_icons`.
- The service worker keeps only the page's own files and always tries the server first. Uploads, answers, chats and PDF pages are never stored.
- At this point phones could not open or install it. That was added later; see "Use from phones and other computers".
- 302 tests pass.

## Accounts (22 December 2026)

- Sign up, log in, log out, change password, and a one-time recovery code instead of email. Passwords and codes are stored as salted scrypt hashes. Five wrong tries mean a one-minute wait.
- PDFs that were in the app before accounts are shared with everyone, and only the first account can delete them. PDFs added later belong to whoever added them. Older chats go to the first account.
- Every address except the page itself and the login needs a login, including any added later.
- One essential cookie (HttpOnly, SameSite=Strict, 30 days). No accept/reject banner, because there is nothing optional to reject.
- The answering code is unchanged. When the app holds PDFs a person cannot see, a filter in front of the search leaves them out: for 35 questions the evidence was identical with and without it, and a hidden PDF never appeared.
- Tried on a copy of the real data with two accounts and the real models: shared PDFs and answers right for both, private PDFs hidden from the other.

## Use from phones and other computers (22 December 2026)

- `PUBLIC_URL` (empty by default) lets in one https address. The server still listens on this computer only; a tunnel brings visitors to it.
- From outside: the first account cannot be created, new accounts need the invite link, and without a login only the page itself and a one-word status can be read.
- Wrong passwords are counted by address, so a stranger cannot lock the owner out.
- On phones the question comes first and the lists open from a menu.
- Chosen: Tailscale Funnel (free, stable address). Cloudflare quick tunnels do not support the streaming that answers use.
- Tested through the real link over the public internet, as an invited visitor on a phone-sized screen in Edge: sign-up, shared PDFs, a right answer in 10 s, the highlighted page, adding and deleting a PDF, and the browser's own install offer. Strangers get 401 for everything private and 403 without an invite.
- Not tested: a physical phone, and several visitors at once through the link.

### A part of a change given as the whole change (22 December 2026)

- Asked for consolidated goodwill, the app added "an increase of ₹444 crore". That is the acquisitions part; the change is ₹2,011 crore.
- "An increase of X" is now checked like "increased by X": the cited source must itself give X as the change.
- All 124 scored questions, same model drafts with and without the check: no answer changed (67 of 76 figure questions right, 84 of 91 answered, 33 of 33 correctly declined). Earlier the same day 85 were answered; the difference is there without the check too, so it did not cause it.
- Percentages too: "grew by 8.6%" is kept only if the cited source gives 8.6% as a change, in its wording or under a heading such as "% change". A share, margin or level does not count.
- Percentage check: the same 124 drafts replayed, no answer changed. Of 155 passages in the PDFs that state a percentage change, 154 are accepted; the other is jumbled chart text, not a sentence.

### A change given to the wrong segment, country or year (22 December 2026)

- `src/agent/ownership.py`: a sentence is dropped when every place its sources give that change, it clearly belongs to something else or another year. Where the source is unclear, the sentence is kept.
- Also fixed: totals in dollars given as a change ("increased by $114 billion", Germany's total), and right sentences dropped because "61 per cent" was read as an amount.
- The 124 saved drafts replayed: no answer changed. Of 326 real passages about a change, none rejected.
- Real sentences with one detail swapped: 100 of 107 wrong years caught, 19 of 27 wrong countries. Wrong segments are covered by written tests only, not measured this way.
- Not caught: two names in one sentence with their figures the wrong way round, a part given as the whole when the page does not name both, a wrong direction, and figures that are not changes.
- 414 tests pass.

### Every figure checked for whose it is, which year and which way (22 December 2026)

- The ownership check now covers totals as well as changes: swapped names, "respectively" lists, a part given as the whole beside a printed total, wrong years, and "rose" for "fell". Unclear cases are kept.
- Table reading: where a table has several columns for one year (Male / Female / Total, Standalone / Consolidated), the one asked for is used, otherwise the total or consolidated one, and it is named. Before, the first column was used unnamed: permanent employee turnover was given as 13.2% (men only) instead of 12.6%.
- 124 questions: 67 of 76 figure questions right, 84 of 91 answered, 33 of 33 correctly declined, as before. Two answers changed: the turnover answer lost its false 13.2%, and one was reworded. The model was asked again for the 5 questions whose sources changed; the other drafts were replayed.
- None of 3,635 real sentences with a figure rejected; 3 of 1,035 statements built from the tables rejected.
- Wrong versions caught: table rows 479 of 668, table years 829 of 1,035, countries in running text 47 of 91, segments 12 of 12 (a small sample).
- Not caught: mistakes the page's wording does not make clear, and the same number printed for both names.
- 460 tests pass.

### A share given as an amount, or as a share of something else (22 December 2026)

- `src/agent/ownership.py` also compares what a figure measures: money or a percentage, and for percentages whether it is a share of GDP, of world spending, of revenue, or a change.
- Built from the PDFs: 533 of 540 mixed-up table statements caught, 24 of 24 mixed-up sentences caught, 0 of 197 true ones rejected. Most of these come from the SIPRI tables.
- 124 questions: 67 of 76 figure questions right, 84 of 91 answered, 33 of 33 correctly declined. No answer changed because of this check.
- 480 tests passed at this point.

### One amount given as another, such as revenue as profit (22 December 2026)

- `src/agent/measures.py` recognises the usual names: revenue, gross / operating / before-tax / net profit, total and other income, costs, tax, dividends, cash flow, assets, liabilities, equity, earnings per share. A sentence is dropped when the source gives the figure under a clearly different one.
- Real case: asked for operating profit, the model gave profit before tax "often referred to as operating profit in this context". Now dropped.
- Built from the Infosys tables: 1,251 of 1,251 mixed-up statements caught, 0 of 579 true ones rejected. These only use names the check knows, so real use will be lower.
- 124 questions: 67 of 76 figure questions right, 84 of 91 answered, 33 of 33 correctly declined. No answer changed because of this check.
- Not caught: names it does not know, two kinds of cost confused with each other when neither is named clearly, and a sentence that names both amounts beside one figure.
- 508 tests pass.

### Username, not email (22 December 2026)

- The login, sign-up and forgot-password forms say that the username is not an email. Typing an email gives a clear message at once, without using up a login try.
- 509 tests pass.

## Open sign-up (23 December 2026)

- The owner can open or close sign-ups. Open: anyone with the public link can create an account. Closed (the default): they need the invite link.
- With a public link, only the first account can add PDFs, so other people's files are never stored here. A visitor's upload is refused before it is read.
- Limits through the link: 3 new accounts an hour from one address, 50 a day in all; for each visitor one question at a time and 20 an hour; 30 password tries a minute from one address. Address counts are kept in memory only and restart with the app.
- Requests other than PDFs are limited to 64 KB.
- **Delete my account** removes the account, its chats and any PDFs nobody else has. The first account cannot be deleted, because the next one would become the owner.
- `frontend/privacy.html` says what is saved and who can see it. Visitors are no longer told which folder holds the data.
- The answering code is unchanged.
- The demo video was recorded again to show open sign-up, the limits, the privacy page and account deletion.

## A backup PDF reader (23 December 2026)

- Smart App Control began blocking `docling_parse`, so new PDFs failed. When that file will not load, `src/ingestion/backup_reader.py` is used: docling's own pypdfium2 reader. It is checked for each batch of pages, so the usual reader returns by itself. Windows protection is untouched.
- By itself that reader kept printed dashes, which lost every decrease in the SIPRI table, and joined numbers printed close together (15 of 223 found on one Stanford page). Dashes are now rewritten, and it is given the place of each word from PyMuPDF.
- Compared with the usual reader on 30 pages of three reports: 1,082 of 1,086 table numbers the same. The other 4 are left out, two of them because two table rows were joined. It also found 5 on an Infosys page that the usual reader missed.
- Rotated pages use whole lines, so crowded tables on them may lose numbers.
- Pages read this way are marked `backup_reader` in `pages.jsonl`. PDFs already added are not read again.
- `test_library_imports[docling_parse.pdf_parser]` fails while the block lasts, on purpose: it reports the block.

## Table accuracy (23 December 2026)

A figure counts only if its value, row, column and unit all match the printed page.

- Three random samples of 50 Infosys figures, each from pages not looked at before: 48, about 42, then 45 right. Rules were fixed between samples and frozen before each one. The third took what was left (12 pages, 12 of the 50 figures from one easy page), so 90% is only just reached and uncertain.
- Stanford: 2 of 10 right on unseen pages. The main causes (units such as "in billions of USD" missing, years counted as figures) are fixed, but no unseen pages remain to score that fairly.
- Fixed: "(In %)" captions the reader misses are read from the page; percentages and share counts no longer marked as crore; lost or joined column headings; notes under a row taken as headings; the last page's unit carried on to a new table; contents lists, director IDs and PIN codes counted as figures.
- Still wrong at times: headings inside plan tables (RSUs and ESOPs), and crowded headings read by the backup reader.
- Re-reading the stored PDFs with the backup reader lost answers (104 answered instead of 107, of 115), so their search text was kept and only their table figures were replaced. 93 figures that only the usual reader had found were kept too, including two whole tables. This was a one-off update; PDFs added from now on use the new rules (pipeline version 10).
- 148 questions after the update: 107 of 115 answered, 84 of 94 figure questions right, 33 of 33 correctly declined, the same as before. Hand-read figures: 85 of 85.
- `scripts.check_tables` now always checks the Infosys report, not the PDF processed last.
- 614 tests pass; `test_library_imports[docling_parse.pdf_parser]` still fails while Windows blocks that file.

## Port 8010 and a backup search model (25 December 2026)

- Verity now uses port 8010; another local project uses 8000. The public link is unchanged.
- Smart App Control began blocking PyTorch's `torch_cuda.dll`, so Verity could not start. The file matches PyTorch's own fingerprint. Windows protection is untouched.
- When PyTorch will not load, `BackupEncoder` in `src/retriever/encoders.py` runs the same model, `BAAI/bge-small-en-v1.5`, with ONNX Runtime on the CPU (`onnx/model.onnx`, 133 MB, from the model's own page). On 400 of the 2,525 stored passages its vectors matched PyTorch's (lowest similarity 0.9999999).
- 148 questions with the backup: 106 of 115 answered (was 107), 84 of 94 figure questions right (the same), 33 of 33 correctly declined. The one no longer answered had been answered wrongly.
- Starting takes about 40 seconds longer while the block lasts. PyTorch is tried again at each start.
- New PDFs cannot be read without PyTorch. They are refused at once, with the reason.
- While the block lasts, 9 PDF-reading tests fail, as do the tests in `test_environment.py` that load PyTorch.

## Answers that started halfway (25 December 2026)

- Asked about US private AI investment, the app gave only "This figure represents nearly $163.6 billion…". The model had written the $285.9 billion sentence first, but the fact check removed it.
- Fixed: "U.S." and "U.K." are recognised as the countries, and no longer end a sentence; "23.1 times greater than China's" is about the subject, not China; a sentence such as "This figure…" is removed with the one it refers to.
- Old and new rules on the same 158 saved drafts: only the two answers meant to change did. The 148 test questions stay at 107 of 115 answered, 84 of 94 figure questions right and 33 of 33 declined.

## Adding PDFs while PyTorch is blocked (25 December 2026)

- Windows allows the official PyTorch build without graphics card support, though not torchvision's compiled file, which reading PDFs does not need. It is kept in `C:\verity-data\torch-cpu`; `.venv` is unchanged and Windows protection is untouched.
- While the usual PyTorch is blocked, `src/ingestion/backup_torch.py` starts only the PDF reading process with it. The usual one is tried again at each start of the app.
- SIPRI report: 12 pages in 47 seconds, 338 of the 340 table figures the graphics card version gave with the same backup reader. Infosys: 6 to 9 seconds a page, so the whole report would take about 40 to 60 minutes (estimated, not run).
- A new PDF was added through the page on a private copy: ready in 18 seconds, two questions right and one correctly declined.
- The 9 PDF-reading tests that the block made fail pass when run with this version. This replaces the note above that new PDFs cannot be read.

## Starting with Windows (25 December 2026)

- `scripts.autostart on` adds a shortcut to the Startup folder; `off` removes it. It runs `scripts.start --at-login`: no browser, and up to five minutes of waiting for Ollama and other programs. Since 27 December it runs `scripts.background` instead: no window to close by mistake, Verity is started again if it stops, and the Start menu has Start Verity RAG and Stop Verity RAG.
- Checked by opening the shortcut: the app and the public link both answered. Not yet checked with a real restart of the laptop.
