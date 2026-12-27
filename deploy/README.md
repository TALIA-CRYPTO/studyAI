# StudyAI production deployment and rollback

This is an **operator-run Linux deployment template**, not a hosted service.
Use one Ubuntu/Debian-style x86_64 host, Python 3.12, SQLite on local persistent
storage, systemd, and an existing independently maintained TLS reverse proxy
such as Nginx. The templates do not install packages, provision a domain,
change firewall rules, obtain certificates or deploy automatically.

## Release gate (before deployment)

In a clean checkout of the reviewed release branch on Linux x86_64:

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes --only-binary=:all: -r requirements.release.txt
python -m pip install -r requirements.lock.txt -r requirements-dev.lock.txt
python -m playwright install chromium
python scripts/release_check.py /tmp/studyai-release-unique
```

The release wheel hashes are for the tested Linux x86_64 CPython 3.12 wheel
selection; use the portable exact-version lock and obtain/verify appropriate
wheel hashes separately for another architecture. Install Node.js and OpenSSL
as operator-maintained test prerequisites. Browser installation may also need
the OS libraries described by Playwright. The gate requires runtime and test
tool pins, all backend tests with features off/on, Chromium end-to-end tests
(including local TLS), smoke tests, frontend escaping tests and a successful
advisory audit. Any missing package, unavailable browser or failed audit is a
failure, not a skipped pass. It writes only synthetic test reports to a fresh
private directory. The gate uses isolated test data and strips cloud keys.
An existing compatible trusted Chromium executable can be supplied via
`STUDYAI_CHROMIUM=/path/to/chromium`; record its actual version and provenance.
The gate does not make any assertion that unknown vulnerabilities do not exist.

## Host preparation

1. Obtain an approved release branch/commit and verify the release gate; pin
   the deployed commit. Do not run the application from an unreviewed patch.
2. Create a dedicated non-login service account e.g. `studyai`. Install code
   under `/opt/studyai`, owned by the operator (not writable by the app user).
   Create a release venv there with Python 3.12, install only
   `requirements.release.txt` with `--require-hashes --only-binary=:all:`, and
   run `python -m pip check`. Keep test tools out of the production venv.
3. Provision private persistent storage at `/var/lib/studyai` mode 0700,
   owned by the service user; use encrypted local storage and a separate private
   encrypted backup location. Do not put the SQLite database on a network share.
   Ensure upload originals and the database are backed up together.
4. Copy `studyai.env.example` to `/etc/studyai/studyai.env`, mode 0600, owned
   by root. Replace the example origin with your actual exact HTTPS origin
   (no trailing slash). Keep cloud AI disabled initially; do not put provider
   keys in Git, commands, browser storage or logs. Registration is closed in
   the sample: temporarily enable `STUDYAI_REGISTRATION_ENABLED=1` only during
   controlled onboarding, then set it back to 0 and restart. This is a gate,
   not an invitation or account-administration system. Existing students can
   sign in while registration is closed.
5. For an existing installation, stop every process **before** migrating.
   Complete and verify a separate backup and a restore drill. Verify the
   ownership of any legacy rows before explicitly approved legacy import.
   Nothing here automatically assigns legacy data to new users.
6. Copy `studyai.service` into the systemd unit directory. Review paths,
   OS policy, limits and service-account UID; `systemd-analyze verify` on the
   target host. Start only after approvals and backup; use
   `systemctl daemon-reload` and `systemctl start studyai` as an authorized
   operator. The template binds loopback only, one worker, no access logs,
   private writable state and a restricted service account. Prevent other
   untrusted local processes from accessing the loopback listener.
7. Configure the real domain and publicly trusted certificate. Adapt
   `nginx.conf.example` to the installed Nginx version and existing http
   context. Test `nginx -t` before an approved reload. Never forward the
   client's incoming Forwarded/X-Forwarded-* values unchanged; the template
   replaces them at the trusted proxy. Do not expose port 8000 publicly.
   Obtain a TLS certificate and arrange renewal independently. Proxy errors
   may include request lines: keep logs private, restrict retention and never
   send query strings or request bodies to external log services.

## Staging acceptance checklist (before public access)

- Real domain/certificate/renewal, HTTPS redirect, HSTS and no mixed content.
- Correct origin accepted; wrong host, HTTP direct requests and cross-origin
  writes rejected. Ensure external clients cannot reach Uvicorn directly or
  bypass proxy rate limiting; only the trusted local proxy is recognized.
- `curl --fail --silent https://YOUR_DOMAIN/healthz` returns
  `{"status":"ok"}`; no document data, version or filesystem paths.
- /docs, /redoc and /openapi.json return 404 under the production profile.
- In a staging-only disposable database, check two isolated accounts, upload
  a synthetic PDF and notes, search, ask, open citation, grade a flashcard,
  edit/replace documents, view dashboard, log out and verify revoked session.
  Close registration; confirm existing login still works.
- Verify DB and upload modes, backup/check/restore, free space alerts, log
  access restrictions, network firewall and incident procedures. Production
  preflight fails on missing pins, wrong origin, unsafe paths or insufficient
  free capacity. Monitoring reports aggregate storage only.
- Run a realistic load test on target hardware; avoid exceeding the single
  worker capacity. Add proxy throttling/connection limits suited to your
  expected traffic. In-process limits reset at restart and are not a
  distributed abuse defense. Public self-registration is not recommended
  without further abuse prevention and account-management controls.

## Backup and rollback

Use the existing offline operations CLI from the code directory as the service
account. Stop all app workers and prevent new traffic before taking the backup.
Choose new destination directories with private existing parents on a separate
volume. Examples (replace paths, do not run against live data without approval):

```bash
python -m app.services.operations check /var/lib/studyai
python -m app.services.operations backup /var/lib/studyai /private/backups/studyai-before-release
python -m app.services.operations restore /private/backups/studyai-before-release /private/studyai-recovery
```

Restore verifies checksums and integrity, rewrites upload paths and clears stale
sessions. Never restore over the existing live directory. If a deployment fails,
stop the new code, retain the current data for investigation, choose the known
good release and a verified backup restored into a **new** private directory,
and adjust service state/write paths and `STUDYAI_DATA_DIR` together. Verify
the recovered workspace before opening traffic. A backup rollback may discard
changes after the snapshot; obtain explicit approval and preserve the failed
state before cutover. Do not automatically delete old backups or orphan files.

## Release limitations

The local gate and synthetic TLS tests do not substitute for target-host
verification. Actual Nginx, DNS, certificate renewal, systemd lifecycle,
remote GitHub publishing, production migration, cloud provider behavior,
student data and sustained production load require separate approval and
validation. The application is extractive; paraphrase coverage remains limited.
