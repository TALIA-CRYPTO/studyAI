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
