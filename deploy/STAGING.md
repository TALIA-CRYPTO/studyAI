# Phase 6: private staging

No cloud resources are created by this repository. This is an operator-run
checklist. Keep SQLite and the local extractive provider; do not copy real
student data or production secrets into staging.

## Proposed host

Use a separate Ubuntu 24.04 LTS x86_64 VPS with 2 vCPU, 4 GiB RAM and local SSD.
DigitalOcean Basic Regular 4 GiB/2 vCPU/80 GiB is the suggested straightforward
option; Frankfurt is a candidate region, subject to a measured connection
from the intended campus and applicable data-location requirements. The
official pricing page shows USD 24/month before backups, tax and domain
costs. Availability and prices may change. Do not buy without owner approval.
A smaller 2 GiB/1 vCPU plan is a cost-saving experiment, not a tested capacity.
See https://www.digitalocean.com/pricing/droplets.

## Local acceptance gate

From the reviewed final checkout on Linux x86_64, install the exact release
wheel hashes and exact dev lock per deploy/README.md. Run:

```sh
python scripts/staging_check.py /tmp/studyai-staging-new
python scripts/release_check.py /tmp/studyai-release-new
```

Use new output directories. The staging harness starts its own loopback-only
single-worker Uvicorn server with a one-day self-signed certificate (trusted
only by the test client, no disabled verification), random synthetic
credentials, and a fresh temporary database. It opens registration only for
fixture creation, restarts with registration shut, and conducts 32 mixed
requests per tier at concurrency 1/4/8. No external target URL is accepted.
It checks owner-scoped search and citations, concurrent question and note
writes, forbidden foreign reads, origin and host checks, headers, anonymous
access, disabled registration/cloud, unsafe filename and oversized JSON,
rate limits, logout revocation, SQLite quick_check and foreign keys. Expected
404s and rate-limit responses are not failures. No credentials, request bodies,
student content or response bodies are included in the aggregate report.

Gate thresholds: zero unexpected failures, p95 <= 1 second per tier, every
security and SQLite integrity check passes. This short small-corpus workload
does not measure sustained load, authentication bursts, large PDFs, WAN
latency, hardware saturation, production throughput or maximum student count.
Retain the report and exact server/browser version and compare future runs
on equivalent hardware. Do not bypass or increase security rate limits to
improve a benchmark.

## Prepare the approved staging server

1. Create reviewed release code checkout under /opt/studyai-staging (not
   writable by the application service). Use a distinct non-login user and
   group studyai-staging; keep SQLite/local uploads on local persistent disk,
   with private 0700 state directory and encrypted backups. Use Python 3.12
   and the hashed Linux wheel lock. Run the complete release gate in a
   separate test venv and record system resources.
2. Copy studyai-staging.env.example to /etc/studyai-staging/studyai.env
   (root owned, 0600), replace the origin with the actual staging HTTPS
   hostname, never reuse production state, and leave signup/cloud off.
   Copy studyai-staging.service to the systemd unit directory after reviewing
   the separate paths, UID, permissions and port 8001. Run systemd-analyze
   verify on target, then start with operator approval.
3. Set up a private network or VPN/SSH access and firewall: SSH only from
   an approved admin source; HTTPS only from approved testers; never expose
   8001. Install a valid certificate for the separate staging hostname.
   Adapt nginx-staging.conf.example; default allowlist admits loopback
   connections only. Add approved source ranges explicitly; never use a
   blanket allow-all. Keep the default-deny firewall in place. Run nginx -t
   before activating, test access both from allowed and disallowed networks,
   and confirm no conflicting virtual hosts. TLS certificate provisioning,
   firewall settings and proxy reload are operator actions.
4. With only synthetic accounts, run the local staging gate on the host.
   Then separately test the actual proxy path: validate trusted TLS,
   correct Host, no public OpenAPI, security headers, untrusted forwarded
   header stripping, logout, cross-origin and cross-account denials,
   registration closure, 413 on oversized body, rate-limit behavior,
   health and private ACL. Use the browser acceptance suite locally and
   manually verify the deployed staging UI using synthetic data.
5. During a separately approved staged load test, record CPU, RAM, disk free
   space, request rates and p95/p99, expected rate-limit responses, zero
   unexpected 5xx/timeouts, and SQLite integrity. Use bounded traffic and
   rate limits; stop on any foreign-data disclosure, integrity or 5xx error.
   The included harness does not send traffic to the actual reverse proxy.
6. Perform offline synthetic backup/restore using deploy/README.md, with
   distinct recovery directory. Confirm service restart preserves data,
   and verify rollback without touching production. Do not promote staging
   data into production.

## Promotion gate

Remote release reviewed, target-host release gate passes, proxy/network
checks pass, backup/restore verified, sustained workload measured against an
agreed student-count target, security issues resolved, and owner approves
public deployment. Single-worker SQLite remains the deployment constraint.
If the actual workload exceeds safe capacity or availability requirements
change, evaluate a migration separately with owner approval.
