"""Bounded, synthetic HTTPS staging acceptance; never targets an existing server."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
import json
import math
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.release_check import FLAGS

USERS = 8
QUESTION = "What does photosynthesis convert?"
FACT = "Photosynthesis converts light energy into chemical energy in glucose."
LIMITS = (1, 4, 8)
HEADERS = {"X-StudyAI-Request": "1"}


def summarize(samples, elapsed):
    """Only aggregate outcomes and latency; never store request or response contents."""
    times = sorted(s["ms"] for s in samples)
    return {"requests": len(samples), "statuses": dict(Counter(str(s["status"]) for s in samples)),
            "failed": sum(not s["ok"] for s in samples),
            "p50_ms": round(times[math.ceil(len(times)*.5)-1], 2),
            "p95_ms": round(times[math.ceil(len(times)*.95)-1], 2),
            "max_ms": round(times[-1], 2), "requests_per_second": round(len(samples)/max(elapsed, .001), 2)}


@contextmanager
def server(root, registration):
    data = root / "data"
    data.mkdir(mode=0o700, exist_ok=True)
    cert, key = root / "cert.pem", root / "key.pem"
    if not cert.exists():
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-keyout", str(key), "-out", str(cert)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        key.chmod(0o600)
    # Bind an ephemeral loopback listener before spawning (no port takeover race).
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(32)
        base = "https://127.0.0.1:" + str(listener.getsockname()[1])
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT")}
        env.update({f"STUDYAI_{flag}": "1" for flag in FLAGS})
        env.update(STUDYAI_ORIGIN=base, STUDYAI_DATA_DIR=str(data), STUDYAI_PRODUCTION_PREFLIGHT="1",
                   STUDYAI_INSECURE_HTTP="0", STUDYAI_ENABLE_CLOUD="0", WEB_CONCURRENCY="1",
                   STUDYAI_REGISTRATION_ENABLED=str(int(registration)), PYTHONDONTWRITEBYTECODE="1")
        process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--fd",
                                    str(listener.fileno()), "--workers", "1", "--ssl-keyfile", str(key),
                                    "--ssl-certfile", str(cert), "--no-access-log", "--no-proxy-headers",
                                    "--limit-concurrency", "32", "--timeout-keep-alive", "5"],
                                   cwd=ROOT, env=env, pass_fds=(listener.fileno(),),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            tls = ssl.create_default_context(cafile=str(cert))
            with httpx.Client(base_url=base, verify=tls, trust_env=False, timeout=.5) as probe:
                for _ in range(100):
                    if process.poll() is not None:
                        raise RuntimeError("Staging server exited during startup")
                    try:
                        if probe.get("/healthz").status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(.1)
                else:
                    raise RuntimeError("Staging health check timed out")
            yield base, tls
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def client(stack, base, tls):
    return stack.enter_context(httpx.Client(base_url=base, verify=tls, headers=HEADERS,
                                            trust_env=False, timeout=10, follow_redirects=False))


def require(response, expected):
    if response.status_code != expected:
        raise RuntimeError(f"Synthetic setup returned {response.status_code}, expected {expected}")
    return response


def exercise(root):
    creds = [{"username": f"synthetic_{i}", "password": secrets.token_urlsafe(24)} for i in range(USERS)]
    ids = []
    with server(root, True) as (base, tls), ExitStack() as stack:
        for i, password in enumerate(creds):
            c = client(stack, base, tls)
            require(c.post("/api/auth/register", json=password), 201)
            note = require(c.post("/api/documents/notes", json={"title": f"Fixture {i}",
                     "content": FACT + f" Synthetic workspace marker studentfixture{i}."}), 201)
            ids.append(note.json()["id"])
    report = {"scope": "disposable loopback TLS, one production-profile worker, local provider only",
              "accounts": USERS, "stages": [], "security": {}}
    with server(root, False) as (base, tls), ExitStack() as stack:
        cs = [client(stack, base, tls) for _ in creds]
        for c, credentials in zip(cs, creds):
            require(c.post("/api/auth/login", json=credentials), 200)
        anon = client(stack, base, tls)
        sec = report["security"]
        def check(name, condition):
            sec[name] = bool(condition)
        def only_own(items, owner):
            return bool(items) and all(x["document_id"] == owner for x in items)
        def work(i, stage):
            c = cs[i]
            def timed(op, fn, validate):
                start = time.perf_counter()
                try:
                    response = fn()
                    return {"op": op, "ms": (time.perf_counter()-start)*1000,
                            "status": response.status_code, "ok": bool(validate(response))}
                except (httpx.HTTPError, ValueError, KeyError, TypeError):
                    return {"op": op, "ms": (time.perf_counter()-start)*1000, "status": "error", "ok": False}
            return [
                timed("search", lambda: c.get("/api/search", params={"q": QUESTION, "document_id": ids[i]}),
                      lambda r: r.status_code == 200 and only_own(r.json()["results"], ids[i])),
                timed("ask", lambda: c.post("/api/questions", json={"question": QUESTION, "document_id": ids[i]}),
                      lambda r: r.status_code == 200 and only_own(r.json()["sources"], ids[i])
                      and "light energy" in r.json()["answer"].lower()),
                timed("note_write", lambda: c.post("/api/documents/notes", json={"title": "Concurrent write",
                      "content": f"Synthetic revision number {stage} for workspace {i}."}), lambda r: r.status_code == 201),
                timed("foreign_document", lambda: c.get(f"/api/documents/{ids[(i+1)%USERS]}"),
                      lambda r: r.status_code == 404)]
        for concurrency in LIMITS:
            start = time.perf_counter()
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                samples = [s for group in pool.map(lambda i: work(i, concurrency), range(USERS)) for s in group]
            elapsed = time.perf_counter()-start
            aggregate = summarize(samples, elapsed)
            aggregate.update(concurrency=concurrency, wall_seconds=round(elapsed, 3),
                             operations={op: summarize([s for s in samples if s["op"] == op], elapsed)
                                         for op in ("search", "ask", "note_write", "foreign_document")})
            report["stages"].append(aggregate)
        c = cs[0]
        health = anon.get("/healthz")
        check("health_minimal", health.status_code == 200 and health.json() == {"status":"ok"})
        check("security_headers", all(h in health.headers for h in ("strict-transport-security", "content-security-policy",
              "x-frame-options", "x-content-type-options", "cache-control", "referrer-policy")))
        check("wrong_host_rejected", anon.get("/", headers={"Host":"invalid.example"}).status_code == 400)
        check("documentation_closed", all(anon.get(p).status_code == 404 for p in ("/docs","/redoc","/openapi.json")))
        check("unauthenticated_denied", anon.get("/api/documents").status_code == 401)
        check("registration_closed", anon.post("/api/auth/register", json={"username":"disabled", "password":secrets.token_urlsafe(24)}).status_code == 403)
        check("cross_origin_denied", c.post("/api/documents/notes", headers={"Origin":"https://invalid.example"},
              json={"title":"Cross origin","content":"test"}).status_code == 403)
        with httpx.Client(base_url=base, verify=tls, trust_env=False, cookies=c.cookies, timeout=5) as no_header:
            check("missing_csrf_header_denied", no_header.post("/api/auth/logout").status_code == 403)
        foreign = c.get("/api/search", params={"q":QUESTION,"document_id":ids[1]})
        check("foreign_search_empty", foreign.status_code == 200 and foreign.json()["results"] == [])
        foreign = c.post("/api/questions", json={"question":QUESTION, "document_id":ids[1]})
        check("foreign_answer_abstains", foreign.status_code == 200 and foreign.json()["sources"] == [])
        check("unsafe_upload_rejected", c.post("/api/documents/upload", files={"file":("../escape.txt",b"synthetic","text/plain")}).status_code == 400)
        check("oversize_json_rejected", c.post("/api/documents/notes", content=b"x"*(512*1024+1)).status_code == 413)
        check("cloud_disabled", c.post("/api/questions", json={"question":QUESTION,"provider":"openai"}).status_code == 409)
        # Deliberately exceed the real per-user question budget, once, on this isolated server only.
        throttled = False
        for _ in range(13):
            response = c.post("/api/questions",json={"question":QUESTION,"document_id":ids[0]})
            if response.status_code == 429:
                throttled = bool(response.headers.get("Retry-After"))
                break
            if response.status_code != 200:
                break
        check("question_rate_limit", throttled)
        token = c.cookies.get("studyai_session")
        check("logout", c.post("/api/auth/logout").status_code == 204)
        check("revoked_session_denied", anon.get("/api/auth/me",headers={"Cookie":f"studyai_session={token}"}).status_code == 401)
        check("isolation_under_load", all(s["operations"]["foreign_document"]["failed"] == 0 for s in report["stages"]))
    with sqlite3.connect(root/"data"/"studyai.db") as conn:
        report["security"]["sqlite_integrity"] = conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        report["security"]["sqlite_foreign_keys"] = not conn.execute("PRAGMA foreign_key_check").fetchone()
    report["thresholds"] = {"unexpected_failures": 0, "p95_ms": 1000, "security_checks": "all pass"}
    report["passed"] = all(sec.values()) and all(s["failed"] == 0 and s["p95_ms"] <= 1000 for s in report["stages"])
    return report


def run(output):
    output = Path(output).absolute()
    output.mkdir(mode=0o700)  # must be new, no overwrite
    try:
        with tempfile.TemporaryDirectory(prefix="studyai-staging-") as directory:
            report = exercise(Path(directory))
    except (RuntimeError, OSError, subprocess.SubprocessError, httpx.HTTPError, sqlite3.Error):
        report = {"passed": False, "error": "Disposable staging setup or execution failed; no live target used."}
    (output/"staging_result.json").write_text(json.dumps(report,indent=2)+"\n")
    return report["passed"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", help="New private directory for aggregate results")
    sys.exit(0 if run(parser.parse_args().output) else 1)
