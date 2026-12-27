# StudyAI — private, multi-user AI study workspace

StudyAI stores personal study documents, retrieves relevant chunks, and produces local or opt-in cloud-assisted answers. It uses FastAPI, SQLite (WAL), and a vanilla JavaScript frontend. The offline engine is extractive, not a generative LLM.

## Setup (Python 3.12)

Create a virtual environment and install the tested runtime dependency closure:

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.lock.txt
```

### Local development only (HTTP)

```bash
export STUDYAI_INSECURE_HTTP=1
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log --limit-concurrency 32
```

PowerShell: use `$env:STUDYAI_INSECURE_HTTP = "1"` instead of export. Open http://127.0.0.1:8000 and create an account. New accounts have an empty private knowledge base. The browser uses a revocable, HttpOnly session cookie; no credentials or API keys are stored in browser local storage.

## Production deployment requirements

- Keep `STUDYAI_INSECURE_HTTP` unset. Serve via HTTPS through a trusted reverse proxy, bind Uvicorn to loopback/private network, and restrict forwarded headers to the trusted proxy IP.
- Set `STUDYAI_ORIGIN` to the exact HTTPS origin (no trailing slash). Requests are same-origin only; no wildcard CORS.
- Run **one worker** with bounded concurrency and reverse-proxy body/time limits. The in-process rate limiter is not distributed; do not use multiple workers without a shared persistent limiter.
- Disable access logs that include query strings (`--no-access-log`); configure the proxy, monitoring and error collectors to avoid document text, question strings, passwords, cookies, and credentials.
- Keep `STUDYAI_DATA_DIR` on a private, access-restricted persistent volume. Back it up securely. SQLite files and original uploads contain personal data; use encrypted storage where appropriate.
- Run workers as a least-privileged user in an OS/container sandbox. PDF processing runs in a separate process with a 15-second wall timeout, POSIX CPU/address-space limits and a concurrency cap; process limits are not a complete isolation sandbox, and Windows does not have the POSIX resource caps.
- Complete the browser integration test, threat assessment, TLS deployment checks and cloud testing before a public release.

## Configuration

| Environment variable | Purpose |
|---|---|
| STUDYAI_DATA_DIR | Database and upload directory (default: project data/) |
| STUDYAI_ORIGIN | Exact public origin; set behind HTTPS proxy |
| STUDYAI_INSECURE_HTTP | Set to 1 **only** for loopback HTTP development |
| STUDYAI_ENABLE_CLOUD | Set to 1 to opt in to server-managed cloud AI; default disabled |
| GEMINI_API_KEY | Server-managed secret, optional |
| OPENAI_API_KEY | Server-managed secret, optional |

New accounts default to offline mode. Cloud use requires server opt-in and a user's provider preference or explicit selection. Cloud providers receive selected excerpts and a question, and can incur costs. Only one explicitly resolved provider is invoked; if it fails, an identified local fallback is returned. Model identifiers are currently inherited from the original code; validate availability and provider privacy settings before enabling cloud. External AI instructions are separated from untrusted context, but prompt injection cannot be considered eliminated merely by prompting.

The settings endpoint stores **only the per-user provider preference**. Keys are not accepted in requests or written to the database. Legacy settings keys are retained, not returned or used; rotate any previously exposed credential and plan a separately approved secure cleanup.

## Legacy database migration

Startup creates additive `users`, `sessions`, `user_settings` tables and ownership indexes using `CREATE TABLE/INDEX IF NOT EXISTS`. Existing documents/questions and their chunks are not deleted or reindexed. First registration is assigned an ID distinct from all existing owner IDs, so legacy data is not automatically handed to a self-registering user. Existing rows are intentionally inaccessible until an operator verifies the legacy owner and approves a specific migration. Back up legacy files first. No real-data migration has been run as part of this change.

## API and limits

Mutation requests include `X-StudyAI-Request: 1`, and browser Origin must match the configured origin. Authentication via session cookie is required for all knowledge-base routes.

- `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`, `POST /api/auth/logout`
- `GET/POST /api/settings`, `GET /api/stats`
- `POST /api/documents/upload`, `POST /api/documents/notes`, `GET /api/documents`, `GET/DELETE /api/documents/{id}`
- `POST /api/documents/{id}/summarize|flashcards|quiz`
- `GET /api/search?q=...&mode=hybrid`
- `POST/GET/DELETE /api/questions`, `DELETE /api/questions/{id}`

Limits: 25 MiB file, 26 MiB total upload body, 512 KiB other request bodies, 300 PDF pages, 1 million extracted characters, 200,000 note characters, 4,000 question/search characters, question top-k 1–6, max 12,000 context characters and 1,024 cloud output tokens. Accept PDF, UTF-8 TXT and Markdown only; scanned-only and encrypted PDFs are rejected. Exact input-token limits depend on provider tokenization; the application enforces a conservative character budget rather than a tokenizer-specific count.

Rate limits: 240 requests/min per IP, 10 registration/login attempts per minute per IP per route, 120 global authentication requests/min, 120 requests/min per account, 12 questions/min per account, 20 document POSTs/min per account, and 60 cloud requests/hour globally. There are four simultaneous upload/auth slots each and two PDF worker slots per process. Sessions expire after 12 hours. Limits are in-memory and reset on restart.

## Tests and baseline evaluation

```bash
python -m unittest discover -s tests -v
python test_api.py
node tests/frontend_security.cjs
python -m pip check
```

All tests use disposable synthetic workspaces. For the optional browser test:

```bash
pip install -r requirements-dev.txt
python -m playwright install chromium
python -m unittest tests.browser_security -v
```

Use `STUDYAI_CHROMIUM` to point to an existing compatible Chromium executable if needed. Scan the pinned runtime closure with `pip-audit -r requirements.lock.txt --no-deps --disable-pip`. Rerun the RAG benchmark using the Phase 1 JSON dataset:

```bash
python -m tests.evaluate_rag /path/to/studyai_phase1_evaluation.json /path/to/studyai_phase2_evaluation.json
```

## Phase 3: correctness and reliability

- New ingestion uses lossless overlapping character windows, preserves indentation and mathematical Unicode, and stores page/index metadata. Existing embeddings retain the same local hash model, 128 dimensions and cosine metric. Missing, non-finite or malformed vectors cannot contribute semantic scores. No existing data is reindexed or migrated by Phase 3.
- Hybrid search combines normalized whole-word coverage with cosine similarity. Lexical and semantic modes apply their own thresholds. The evidence selector requires meaningful term coverage, excludes obvious directives, and returns exact excerpts only with their used chunk citations. Insufficient evidence yields an explicit abstention and no citation. The API's legacy `confidence` field and source scores indicate retrieval relevance, **not calibrated correctness**.
- An optional cloud model selects from eligible excerpts using structured JSON; the server rejects unrecognized IDs, fabricated quotes and malformed responses. A failed cloud call falls back to local extraction. Requests have a 20-second total deadline, three-second connection timeout, ten-second operation timeout, and at most one retry for connection failures or selected transient HTTP statuses; ambiguous read/write failures are not retried.
- Note and upload duplicate detection is serialized per user; identical normalized text returns HTTP 409. Chunk preparation occurs outside the write transaction. SQLite waits at most three seconds for a lock and returns HTTP 503 with Retry-After when busy. Original files are cleaned only after committed deletion and only if unshared. A crash or cleanup error may leave an orphan file requiring an operator-approved cleanup. Historic answers remain saved, but unavailable or invalid citations are removed from history responses.
- Summary and quiz select representative excerpts across the document rather than only its first chunks; flashcards retain exact definitions. Quiz distractors are source-derived vocabulary, not asserted facts. Chat restores up to 30 saved question/answer pairs once per page load.
- Rerun Phase 3 on the identical synthetic question set and report retrieval separately from citations:

```bash
python -m tests.evaluate_rag /path/to/studyai_phase2_evaluation.json /path/to/studyai_phase3_evaluation.json
```

## Remaining limitations

The offline engine deliberately extracts rather than fabricating synthesized answers; lexical heuristics may miss paraphrases, ambiguous concepts, multi-hop questions, and nuanced negation. Extractive support does not prove the document itself is true. Scanned PDFs and complex layout/table extraction are unsupported or imperfect. Previously stored chunks retain their original boundaries until an explicitly approved reindex; normalized duplicate hashes still ignore case and whitespace. Historical answers from earlier versions may contain unsupported claims; they are not rewritten. Cloud model availability, actual latency/cost, large-corpus load, crash recovery and multi-process behavior require separate validation. No URL ingestion or external retrieval cache is implemented. SQLite and per-process limiters must be reassessed before scaling horizontally. Phase 4 features require separate approval.

## Phase 4A: opt-in evaluation, citation verification, operational monitoring

### Expanded evaluation (no application flag needed)

Run `python -m tests.evaluate_expanded /tmp/expanded.json` to evaluate 100 authored synthetic questions using a separate temporary SQLite database, real authentication and quotas, and local retrieval only (top-k=4). The suite has 70 development cases and 30 disjoint-topic held-out cases; use the development split for tuning and the held-out split for evaluation. The held-out fixture is visible in the repository, not a secret independent test set.

The suite includes direct, paraphrased, multi-document, contradictory, unanswerable, prompt-injection, long-document, and foreign-account cases, plus explicit direct-ID access checks. The largest workload has about 1,300 chunks. Expected facts and sources are authored, not inferred from model outputs. All required facts must be present in retrieved and cited exact excerpts; every rendered evidence line and citation is checked for exact text and metadata. Unexpected sources are reported relative to the annotated expected set (a conflicting source is not necessarily irrelevant). This is strict extractive evidence coverage, not human semantic grading, and the benchmark does not establish real-world accuracy or PDF layout/OCR quality. All fixtures are synthetic notes; no real student data, external AI, or production reindexing is used. Timings are in-process endpoint times, sensitive to machine load.

Continue to rerun the original 24-case benchmark for backward compatibility:

```bash
python -m tests.evaluate_rag /path/to/studyai_phase3_evaluation.json /tmp/original24.json
python -m unittest tests.test_evaluation -v
```

### Interactive source verification

Set `STUDYAI_SOURCE_VERIFICATION=1` (disabled unless explicitly enabled). Chat's inline source labels and citation buttons open a keyboard-accessible read-only excerpt viewer. The server verifies the saved question belongs to the caller, the chunk was actually cited in the answer, and every cited quote still exists in the current owned chunk. It returns the document title, page, chunk index and up to four exact quotes, each with at most 400 characters of surrounding context on either side within that chunk. Each quote is bounded to 2,000 characters. All document text is rendered as text, not HTML. Unavailable, deleted, uncited, mismatched or unowned sources return the same generic 404. Historical answers from before explicit used-citation markers may not be verifiable; citations removed from history appear unavailable rather than silently linking to other text.

API: authenticated `GET /api/questions/{question_id}/sources/{chunk_id}`. Question responses and history include the additive boolean `source_verification_enabled` for the UI. Nothing new is stored. Disable the flag to retain the existing document-inspection behavior.

### Performance and reliability monitoring

Set `STUDYAI_MONITORING=1` (disabled unless explicitly enabled). The server writes a periodic structured aggregate `studyai_metrics` entry to the operator's Uvicorn error log at INFO level, and a final snapshot at graceful shutdown. Control cadence via `STUDYAI_MONITORING_INTERVAL_SECONDS` (default 60, clamped to 10–3600). Enable or disable both flags with normal environment configuration before starting the process:

```bash
STUDYAI_SOURCE_VERIFICATION=1 STUDYAI_MONITORING=1 python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log --limit-concurrency 32
```

Telemetry contains:
- Fixed request classes (question, search, note, upload) and status-group counts, including failed/aborted operations.
- Retrieval, generation and whole-request timings, with cumulative counts and median/p95 over the most recent 512 observations per timing class.
- Committed answers, abstentions, SQLite contention/errors, cloud fallbacks, provider POST attempts/retries, responses, failures, timeouts, and provider-reported input/output token totals.
- Process peak RSS on supported Linux/macOS systems (not per-request memory or PDF child-process memory); unavailable on unsupported platforms.
- Estimated external model cost in USD. Zero when no provider POSTs occurred; null when usage or price is unknown, including failed attempts that may incur charges. Optional operator-configured prices per million tokens: `STUDYAI_OPENAI_INPUT_USD_PER_MILLION`, `STUDYAI_OPENAI_OUTPUT_USD_PER_MILLION`, `STUDYAI_GEMINI_INPUT_USD_PER_MILLION`, `STUDYAI_GEMINI_OUTPUT_USD_PER_MILLION`. Estimation uses reported tokens and configured prices, not authoritative billing, cached-token discounts, or pricing discovery.

Metrics are in-memory, process-local, reset on restart, and bounded (fixed labels, at most 512 timing samples per class). There is no metrics HTTP endpoint, external collector, persistence or per-user labels. Keep operator logs private and disable access logs as shown; URLs, request bodies, prompts, raw exceptions, cookies, secrets, user IDs, document text, and filenames are not included in telemetry. Multi-worker aggregation, real cloud billing and production concurrency remain untested.

Run the new regression checks with:

```bash
python -m unittest discover -s tests -v
python -m unittest tests.browser_security tests.browser_sources -v
node tests/frontend_security.cjs
```

The 100-case suite reveals weaknesses that the original 24 direct-heavy cases did not expose (especially paraphrases, multi-document evidence and conflicting claims). Phase 4A intentionally leaves retrieval and generation policy unchanged; use these measurements to propose Phase 4B rather than tuning to the held-out set.

## Phase 4B: optional offline evidence improvements

Set the following flags before starting the server. Each defaults off; the last three operate only when the concept-aware retrieval flag is enabled.

| Flag | Effect |
| --- | --- |
| `STUDYAI_SEMANTIC_RETRIEVAL=1` | Concept-aware hybrid search and extractive evidence selection |
| `STUDYAI_MULTI_DOCUMENT=1` | Reserve retrieval capacity for each explicit question facet; require evidence for every facet |
| `STUDYAI_CONTRADICTIONS=1` | Preserve competing source accounts and show a potential-conflict/version warning |
| `STUDYAI_STRICT_ABSTENTION=1` | Reject unsupported explicit measurements, mismatched named anchors, missing quantities and unsupported negative requests |

Example:

```bash
STUDYAI_SEMANTIC_RETRIEVAL=1 STUDYAI_MULTI_DOCUMENT=1 STUDYAI_CONTRADICTIONS=1 STUDYAI_STRICT_ABSTENTION=1 STUDYAI_SOURCE_VERIFICATION=1 STUDYAI_MONITORING=1 python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log --limit-concurrency 32
```

### Retrieval and limits

The enhanced hybrid ranker uses deterministic educational terminology aliases, inflection normalization, a small number of directional concept-category expansions and weighting of broad framing terms. It ranks only caller-owned, category/document-filtered SQLite rows. It needs no network, new package, model download, vector conversion, schema change or reindex. The explicit lexical and legacy hash-vector semantic search modes remain unchanged; when the flag enables hybrid mode, its `semantic_score` is normalized concept coverage, not an embedding cosine score or a calibrated probability. The hybrid ranker still scans the scoped corpus, so large-corpus performance remains workload-dependent. Semantic aliases are retrieval hints and never evidence themselves; all answers consist of exact retrieved and revalidated excerpts.

Explicit multi-part questions reserve candidates for up to four decomposed facets within the requested top-k. All facets must have qualifying evidence; insufficient top-k or a missing/filtered facet causes abstention. This is not arbitrary multi-hop reasoning or calculation. The comparison policy preserves different accounts from distinct documents for explicit version/contradiction requests; it also detects some comparable numeric, polarity and version differences within the same subject. It bounds pairwise work (up to 48 candidate passages, at most eight per document). Its warning is intentionally tentative: it cannot reliably detect every implicit categorical contradiction, confirm factual truth, or reconcile differing scopes and units. Explicit comparisons with fewer than two suitable sources abstain. Cloud selection cannot omit a required facet or one side of a flagged conflict.

The strict guard requires explicit numerical evidence in requested units, and checks named anchors and negative phrasing before generation. It never converts units or computes missing measurements from formulas. These are English-oriented heuristics, not a proof that every excerpt fully answers every question. They can conservatively abstain on valid paraphrases. Citations and the existing exact-source viewer retain their original format and ownership checks. The potential-conflict notice is saved with the answer; it is a procedural warning, not a generated factual claim. The expanded benchmark scores it separately and counts it as unsupported when it lacks two distinct, valid cited sources.

### Reproduce measurements

```bash
python -m unittest discover -s tests -v
python -m unittest tests.browser_security tests.browser_sources -v
python -m tests.evaluate_rag /path/to/studyai_phase3_evaluation.json /tmp/original24.json
python -m tests.evaluate_expanded /tmp/expanded100.json
```

Set the flags cumulatively to compare semantic retrieval, multi-document evidence, potential conflicts, then strict abstention against Phase 4A. The 24- and 100-question suites are unchanged (the scorer records the exact procedural warning separately). The 100-case corpus is synthetic and the held-out topics are visible in the repository; exact fact presence is not human semantic grading. A returned competing account can increase the benchmark's unexpected-source count when only one source was annotated as expected, even though it is an important disclosure. Review both that metric and the actual cited evidence. Live providers, production concurrency, real-world semantic-model accuracy and OCR are not validated by this benchmark.

## Phase 4C: private feedback and spaced repetition

Both features are independently opt-in, and do not require cloud AI or the Phase 4B ranking flags.

| Flag | Effect |
| --- | --- |
| `STUDYAI_ANSWER_FEEDBACK=1` | Save, change or withdraw a categorical rating on a saved answer |
| `STUDYAI_SPACED_REPETITION=1` | Create persistent cited flashcards, review due cards and see subject progress |

Set these environment variables before restarting the application. Startup adds the `answer_feedback` and `review_cards` tables and a review-due index transactionally and idempotently, even with the flags off. Back up your database before deployment. Existing documents, questions and embeddings remain intact; no reindex is required. Disabling a flag hides that feature without deleting its records.

### Answer feedback

Students can rate their own stored answers as helpful, incorrect, incomplete, irrelevant, or incorrect citation. Each answer has at most one rating; the student can change or remove it, and history restores it. Ratings are private, with no free-text collection, automatic training, external transmission or cross-account dashboard. Deleting the question or clearing history removes its rating through a foreign-key cascade.

API: authenticated `GET/PUT/DELETE /api/questions/{question_id}/feedback`; PUT body `{"rating":"helpful"}`. Mutations require the existing CSRF header and are rate-limited to 30/min per account.

### Cited daily revision

Under Flashcards, select an owned document and add it to the review deck. The existing manual flashcard mode remains available. Up to ten extractive definition cards are created from a document's exact source sentences, without a cloud call. Repeated or simultaneous generation does not duplicate cards or reset their schedules. Review sessions show up to 20 due questions in the UI (API limit 30), with answers and highlighted evidence revealed on demand. Each grade is applied once against the displayed revision; stale or duplicate grades require a queue refresh.

| Rating | Next interval |
| --- | --- |
| Again | 10 minutes, reset interval |
| Hard | 1 day initially; then round up 1.2 times the previous interval |
| Good | 1 day initially; then at least 3 days or twice the previous interval |
| Easy | At least 4 days or three times the previous interval |

Intervals are capped at 365 days. Server timestamps are UTC; “reviewed today” counts distinct cards last reviewed during the current UTC day. The next due date is displayed in the browser's local timezone. Subject summaries include up to 50 categories, sorted by due then difficult count; difficult means last rating Again or Hard. This is a simple deterministic scheduler, not a validated memory model or complete review-event history. No push reminders or learning-effectiveness claims are made.

All reads and writes are scoped to the current document owner; cards whose exact quote no longer exists are omitted, and deleting their source chunk or document cascades to its cards. Documents without recognized definitions may produce no cards.

API: authenticated `POST /api/reviews/documents/{document_id}`, `GET /api/reviews/due?limit=20`, `GET /api/reviews/overview`, `GET /api/reviews/cards/{card_id}`, `POST /api/reviews/cards/{card_id}/grade` with `{"rating":"good","revision":0}`. Mutations require the CSRF header, with generation capped at 10/min and grading at 60/min per account.

### Verification

```bash
python -m unittest discover -s tests -v
python -m unittest tests.browser_security tests.browser_sources tests.browser_learning -v
node tests/frontend_security.cjs
python test_api.py
```

Use both Phase 4C flags and all Phase 4A/B flags for comparison with the Phase 4B original and expanded synthetic benchmarks. Feedback and review features do not alter retrieval, generation, citations or model costs. Absolute latency varies by machine and load. Real student data, actual learning outcomes, live cloud service behavior and production deployment were not tested.

## Phase 4D: operational recovery, evidence refinement, bounded retrieval, editing and dashboard

SQLite remains the only database. All new runtime behaviors are independently opt-in except the additive document-revision migration and citation revalidation. No new runtime packages or paid services were added.

| Flag | Purpose |
| --- | --- |
| `STUDYAI_PRODUCTION_PREFLIGHT=1` | Reject insecure production settings; include aggregate disk capacity in Phase 4A monitoring |
| `STUDYAI_EVIDENCE_REFINEMENT=1` | With Phase 4B semantic/strict flags, recognize explicit arithmetic formulas and prefer distinct evidence for equally matching facets |
| `STUDYAI_BOUNDED_RETRIEVAL=1` | With Phase 4B semantic hybrid mode, stream scoped rows and retain only top-k and facet champions |
| `STUDYAI_DOCUMENT_EDITING=1` | Edit existing notes and metadata, replace uploaded files and incrementally update chunks |
| `STUDYAI_PERSONAL_DASHBOARD=1` | Show private feedback, review progress, recent cards and suggested next action |

### Operator backup and restore (offline)

Stop **all** app workers before backup or restore. These utilities are intentionally CLI-only, never web endpoints. On a trusted machine with access to the private data directory:

```bash
python -m app.services.operations check /private/studyai-data
python -m app.services.operations backup /private/studyai-data /private/backups/studyai-2026-12-27
python -m app.services.operations restore /private/backups/studyai-2026-12-27 /private/studyai-restored
```

Backup destination and restore destination must be new directories with existing trusted parents, outside the source. A backup uses SQLite's backup API (including committed WAL data), copies referenced upload originals and creates a SHA-256 manifest. It rejects missing or out-of-directory originals, symlinks, integrity/foreign-key errors and incomplete backups. Restore verifies checksums and integrity, rewrites original-file paths into the new data directory, and invalidates old sessions. It never overwrites an active data directory. Successful recovery includes accounts, documents/chunks, history, ratings and review state. The SHA-256 manifest detects accidental corruption, not malicious tampering by someone who can rewrite both the manifest and files. Protect and encrypt backups externally, retain them under an operator-approved policy and test restoration before switching the application's data directory. There is no unattended backup scheduler, automatic retention/deletion, or production cutover.

`STUDYAI_PRODUCTION_PREFLIGHT=1` requires an exact HTTPS origin, secure cookies, `WEB_CONCURRENCY=1` (or unset), a private non-symlink data directory (POSIX permissions exclude group/other), and at least 64 MiB free. It does not inspect a reverse proxy or detect every way to launch multiple workers; the operator must still enforce HTTPS and one worker. With monitoring enabled it emits aggregate free/total disk bytes without paths or content; there is no continuous write quota or alert delivery. Synthetic backup/restore, corruption rejection, abrupt uncommitted SQLite-write rollback and concurrent two-account requests are tested.

### Evaluation and retrieval

The 24- and 100-question Phase 4C benchmarks remain unchanged. `python -m tests.evaluate_independent /tmp/independent30.json` adds 30 synthetic cases across astronomy, ecology and electronics, authored in this phase (not a blind third-party benchmark). Formula detection requires explicit equality and arithmetic cues, with matching subject terms for formula requests; it never computes missing values. Equal-coverage multi-facet candidates prefer distinct relevant passages. This remains an extractive heuristic, not a general semantic reasoning model. Unanswerable and adversarial safeguards remain enabled.

`python -m tests.evaluate_search_scale /tmp/scale.json` compares exact rankings, median time and Python allocation peaks for 100, 1,000 and 5,000 synthetic owned chunks. Bounded retrieval avoids loading unused embeddings and full ranked results; it retains global top-k plus up to four facet champions, with a bounded request-local metadata cache. It still scores the whole owner/category/document-scoped corpus; it is not constant-time, and it does not implement FTS indexing. FTS5 was available in the test SQLite build, but an FTS-only prefilter could drop concept matches. No production reindex or cross-user cache is introduced. Measured allocation peaks exclude SQLite/native allocations, and timings vary with machine/load.

### Editing and incremental indexing

Startup transactionally adds `documents.revision INTEGER NOT NULL DEFAULT 0` if missing; prior document and chunk data are not rewritten. Back up first; no production migration was performed.

Authenticated `GET/PATCH /api/documents/{id}/edit` reads and updates the current revision. PATCH accepts revision plus optional title, category, tags and note content. An unchanged edit is a no-op. Legacy notes that cannot be exactly reconstructed from their indexed windows/hash offer metadata editing only. Uploaded files support authenticated multipart `POST /api/documents/{id}/replace` with file and revision using the original validated PDF/TXT/MD parsing and body limits. Replacement is explicit and does not silently apply unsaved metadata. Edit and replacement mutations have a 10/min account limit, plus existing authentication, CSRF and upload controls. Stale concurrent writes return 409.

The index keeps identical chunks at the same location and reuses valid embeddings for unchanged content; changed chunks receive new identities. Changed/deleted evidence invalidates historical citations rather than silently pointing them at new text. Existing answer text is retained as history. Flashcards with an exact surviving source sentence keep their schedules; absent evidence removes the card through cascade. A replacement file is written and flushed before the SQLite commit; only afterward is an unshared original in the private upload directory removed. A crash can leave an orphan file; cleanup remains separately operator-approved. The UI warns before replacing a file or editing note content.

### Personal study dashboard

`GET /api/stats` now optionally returns a per-account `study_dashboard` snapshot. It shows due/reviewed/difficult cards, subject progress, up to five recently reviewed cards and five recent categorical feedback entries, plus a deterministic suggested next action. It respects feedback and review flags, uses only existing private records and does not infer mastery or retain new personal analytics. Counts represent distinct cards' latest state; “today” uses UTC. It is not a study calendar, reminder service or full review-event log.

### Reproduce Phase 4D verification

```bash
python -m unittest discover -s tests -v
python test_api.py
node tests/frontend_security.cjs
python -m unittest tests.browser_security tests.browser_sources tests.browser_learning -v
python -m tests.evaluate_rag /path/to/studyai_phase3_evaluation.json /tmp/original24.json
python -m tests.evaluate_expanded /tmp/expanded100.json
python -m tests.evaluate_independent /tmp/independent30.json
python -m tests.evaluate_search_scale /tmp/scale.json
```

Run comparisons with all Phase 4A–4C switches and the relevant Phase 4D flags. The fresh environment lacked a working Chromium binary, and the download was blocked, so the two new UI scenarios (note editing and personalized dashboard) and previous browser scenarios must be run on a browser-equipped machine before deployment. The available pypdf version differed from the locked version; install the pinned closure and repeat security/PDF verification before releasing. Production infrastructure, live cloud providers, real student data, retention outcomes, and sustained multi-worker/large-scale load were not tested.

## Phase 5: release verification and deployment

For an operator-run deployment, see [deployment and rollback guide](deploy/README.md).
The production profile checks the exact Python 3.12 runtime dependency lock,
private upload/database paths, HTTPS scheme and configured Host, and hides
interactive API documentation. It returns only a minimal readiness status at
`/healthz`. Set `STUDYAI_REGISTRATION_ENABLED=0` to close new signup while
keeping existing-account login available; the production template defaults to
closed signup. New-account creation remains enabled in development unless set
otherwise. Use a private state directory, one worker, a trusted TLS proxy and
no access logs as described in the guide.

`requirements.release.txt` contains verified SHA-256 wheel hashes for Linux
x86_64 CPython 3.12. `requirements-dev.lock.txt` fixes the full test-tool
dependency closure. Run `python scripts/release_check.py /tmp/studyai-release-unique`
from the pinned test environment; optional `STUDYAI_CHROMIUM` selects a
compatible trusted executable. The script fails closed on pin, backend, UI,
smoke, or advisory-audit failures. It never deploys or touches a live database.
The example systemd and Nginx templates require target-host review and real
certificate configuration. No deployment or production data migration was
performed by this phase.

### Vercel deployment (optional hosted profile)

See [deploy/VERCEL.md](deploy/VERCEL.md) for the dedicated Turso libSQL,
private Vercel Blob, shared rate-limit and release-gate configuration.
Do not deploy local SQLite storage into a serverless temporary directory.
The local SQLite deployment and 25 MiB upload limit remain supported; the
hosted profile caps individual originals at 4,000,000 bytes. Live provider
acceptance and cloud recovery testing are required before public access.
