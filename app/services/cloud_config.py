"""Vercel runs only with explicit durable storage and fail-closed settings."""
import os
from urllib.parse import urlsplit


def hosted():
    return os.getenv("STUDYAI_DEPLOYMENT") == "vercel" or os.getenv("VERCEL") == "1"


def validate():
    if not hosted():
        return
    if os.getenv("STUDYAI_DEPLOYMENT") != "vercel":
        raise ValueError("Vercel requires explicit durable storage configuration")
    origin = urlsplit(os.getenv("STUDYAI_ORIGIN", ""))
    database = urlsplit(os.getenv("TURSO_DATABASE_URL", ""))
    if (origin.scheme != "https" or not origin.hostname or origin.username or origin.password
            or origin.path or origin.query or origin.fragment):
        raise ValueError("Exact HTTPS deployment origin required")
    if (database.scheme not in ("libsql", "https") or not database.hostname
            or not database.hostname.endswith(".turso.io") or database.username or database.password
            or database.path not in ("", "/") or database.query or database.fragment or database.port not in (None, 443)):
        raise ValueError("A Turso Cloud database URL is required")
    if not os.getenv("TURSO_AUTH_TOKEN"):
        raise ValueError("Turso database credential required")
    if not (os.getenv("BLOB_READ_WRITE_TOKEN") or (os.getenv("BLOB_STORE_ID") and os.getenv("VERCEL_OIDC_TOKEN"))):
        raise ValueError("Private Blob store credential required")
    if len(os.getenv("STUDYAI_RATE_LIMIT_SECRET", "")) < 32:
        raise ValueError("Stable rate-limit secret required")
    if os.getenv("STUDYAI_PRODUCTION_PREFLIGHT") != "1" or os.getenv("STUDYAI_INSECURE_HTTP") == "1":
        raise ValueError("Hosted deployment requires production HTTPS preflight")
    if os.getenv("STUDYAI_ENABLE_CLOUD") != "0":
        raise ValueError("Hosted deployment initially requires local AI only")


def max_upload_bytes():
    # Vercel's default request-body limit includes multipart overhead.
    return 4_000_000 if hosted() else 25 * 1024 * 1024
