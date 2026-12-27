# Vercel + Turso deployment

This hosted profile is separate from the existing SQLite/local-files profile.
It intentionally refuses to run on Vercel without durable storage, an exact
HTTPS origin, and shared rate limiting. A local SQLite file in /tmp is never
used as a fallback. This release starts local-only (extractive) AI, private
document storage, and closed signup. It has not been validated against live
Turso/Vercel credentials or the Vercel runtime yet.

## 1. Publish and review the release

Use the reviewed Git branch, not an old copy of main. Do not put a database,
original files, tokens, environment files or credentials in Git or build
artifacts. The Vercel FastAPI preset discovers root main.py; Python 3.12 is
pinned. requirements.txt includes the exact runtime and hosted SDK pins.
The existing local deployment still works with the base release wheels.

## 2. Reproduce the release gate

On Linux x86_64 with CPython 3.12, in a fresh isolated test environment:

```sh
python -m pip install --require-hashes --only-binary=:all: -r requirements.release.txt -r requirements-vercel.release.txt
python -m pip install -r requirements.lock.txt -r requirements-vercel.lock.txt -r requirements-dev.lock.txt
python -m playwright install chromium
python scripts/release_check.py /tmp/studyai-vercel-gate-new --hosted-deps
```

The hash lists correspond to tested wheels. A different architecture needs
verified hashes for its own wheel selection. The gate removes Vercel, Turso,
Blob and model-provider credentials from test subprocesses. Adapter tests use
the **actual pinned libsql-py engine on a local disposable file**, and a mocked
Vercel Blob SDK. They do not establish actual provider connectivity or remote
commit/read semantics. The complete gate additionally runs the original local
backend, browser and staged load/security checks and dependency audit.

## 3. Configure preview resources

In your own authorized Vercel/Turso accounts, create a **dedicated empty libSQL
database** (Turso Cloud supports two engines; choose libSQL, not the new Turso
engine for this driver). The CLI quickstart uses `turso db create NAME` without
the `--tursodb` flag for libSQL. Use a database-scoped application token, not an
organization-wide token. Separately create a **private** Vercel Blob store
and connect it to the preview project. Use OIDC authentication where
available. Separate preview and production databases and Blob stores.
Confirm the current plan, quota, spending limits, and data location before
provisioning; don't add a paid plan without the owner's approval.

Set these server-only Vercel environment variables (do not use NEXT_PUBLIC
or other client-visible prefixes):

| Name | Value |
| --- | --- |
| STUDYAI_DEPLOYMENT | vercel |
| STUDYAI_ORIGIN | Exact HTTPS preview or production origin, no trailing slash |
| STUDYAI_PRODUCTION_PREFLIGHT | 1 |
| STUDYAI_INSECURE_HTTP | 0 |
| STUDYAI_ENABLE_CLOUD | 0 |
| STUDYAI_REGISTRATION_ENABLED | 0 |
| STUDYAI_RATE_LIMIT_SECRET | Random secret of at least 32 characters, stable within environment |
| TURSO_DATABASE_URL | The dedicated libSQL database URL |
| TURSO_AUTH_TOKEN | Scoped secret database token |
| BLOB_STORE_ID, VERCEL_OIDC_TOKEN | Injected by connected private Blob store |
| BLOB_READ_WRITE_TOKEN | Only if OIDC is unavailable, scoped secret |
| STUDYAI_SOURCE_VERIFICATION | 1 |
| STUDYAI_MONITORING | 1 |
| STUDYAI_SEMANTIC_RETRIEVAL | 1 |
| STUDYAI_MULTI_DOCUMENT | 1 |
| STUDYAI_CONTRADICTIONS | 1 |
| STUDYAI_STRICT_ABSTENTION | 1 |
| STUDYAI_EVIDENCE_REFINEMENT | 1 |
| STUDYAI_BOUNDED_RETRIEVAL | 1 |
| STUDYAI_ANSWER_FEEDBACK | 1 |
| STUDYAI_SPACED_REPETITION | 1 |
| STUDYAI_DOCUMENT_EDITING | 1 |
| STUDYAI_PERSONAL_DASHBOARD | 1 |

Origin changes require updating this variable and redeploying. Do not derive
it from an untrusted Host header. Keep all preview environments separate.
Use only documented Vercel ingress IP headers; avoid enterprise custom
trusted-proxy overrides unless independently reviewed. Keep platform logs
private and do not enable request-body logging.

## 4. Initialize only the new empty cloud database

With the dedicated preview variables configured in your local secure
environment (never echo credentials into logs or chat), run the reviewed
schema initialization script in the isolated Python environment:

```sh
python scripts/init_vercel_db.py --confirmed-empty
```

This refuses databases with existing user tables, and never copies a real
local database or uploaded files. It creates the existing tenant-scoped
schema plus shared rate windows. Cold-starts verify readiness, but do not
apply schema changes. A future migration of real student data requires a
separately approved backup, ownership verification, and migration plan.

## 5. Deploy a private preview, then verify

Import the Git branch in Vercel's FastAPI preset or use an authenticated
Vercel CLI in the exact reviewed checkout. Do not deploy an old remote
branch or a directory containing credentials. Keep deployment restricted
to approved testers. Use the exact configured HTTPS origin. The local
profile remains available independently.

Before promoting to production, on dedicated synthetic preview resources:
- Confirm /healthz returns 200 and only {"status":"ok"}, and that wrong
  hosts, HTTP, public API documentation and cross-origin writes are rejected.
- Enable registration temporarily only on the test preview; create two
  synthetic users, close registration, and confirm existing login works.
- Upload a tiny synthetic PDF and TXT: verify subprocess PDF parsing,
  initial retrieval, citations, note edits, replacement, and deletion.
  Verify private object metadata exists and anonymous direct access to the
  original is denied. No Blob URLs or credentials are exposed to the browser.
- Verify cross-user retrieval, document IDs, source inspection, feedback and
  flashcards fail closed; verify logout and revoked sessions.
- Force a cold start or redeploy with the same preview storage: confirm the
  synthetic accounts, questions, files and notes persist and old sessions
  remain revoked. Check actual Turso remote transaction and foreign-key
  semantics including rollback and cascades, and rate limits across
  distinct function instances. Check trusted Vercel forwarded IP and HTTPS
  scheme behavior. Do not bypass host checks to make deployment work.
- Exercise upload size limits. Hosted original cap is 4,000,000 bytes
  (multipart request cap 4,400,000 bytes), intentionally below Vercel's
  default request limit. The UI reflects the hosted cap. Local mode retains
  25 MiB. Larger files require a separately designed direct private-upload
  protocol; no unsupported public upload workaround.
- Measure network latency, database queries/writes per request, billable
  use, concurrency and platform rate limits. The local 8-user test is not
  a Vercel capacity benchmark. Stop on data leakage, unexpected 5xx or data
  integrity errors; do not weaken limits.
- Inspect only aggregate metrics. Verify database backups, Blob backup or
  export and restoration into separate resources with session revocation.
  The existing local filesystem backup CLI does not back up cloud resources.
  Cloud backup/restore and orphan inventory need operator verification.
  Preserve ambiguous-commit objects rather than risking data loss; never
  delete orphan candidates without checking database references and approval.

Promote only after all actual-host checks pass; provision production resources
separately and repeat the acceptance checks. Roll back by redeploying the known
good commit without changing storage, or use a verified separate restore if
data repair is needed. Never restore over or delete the live database.

References (provider documentation):
- https://vercel.com/docs/frameworks/backend/fastapi
- https://vercel.com/docs/functions/limitations
- https://vercel.com/docs/vercel-blob/private-storage
- https://vercel.com/docs/headers/request-headers
- https://github.com/tursodatabase/turso-docs/blob/main/quickstart.mdx
- https://github.com/tursodatabase/turso-docs/blob/main/sdk/python/quickstart.mdx
