"""Session authentication and bounded request controls for a single web worker."""
import hashlib
import ipaddress
import hmac
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from starlette.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.database import get_db
from app.services.cloud_config import hosted, validate

COOKIE = "studyai_session"
SESSION_SECONDS = 12 * 60 * 60
MAX_BODY = 26 * 1024 * 1024
MAX_JSON = 512 * 1024
MAX_KEYS = 10000
_lock = threading.Lock()
_windows = OrderedDict()
_upload_slots = threading.BoundedSemaphore(4)
_auth_slots = threading.BoundedSemaphore(4)


def rate_limit(key: str, limit: int, seconds: int = 60):
    """Bounded, per-process fixed windows. New keys fail closed when full."""
    if hosted():
        from app.services.shared_limits import enforce
        return enforce(key,limit,seconds,MAX_KEYS)
    now = time.monotonic()
    with _lock:
        # Remove expired entries before admitting a new key.
        expired = [k for k, (deadline, _) in _windows.items() if deadline <= now]
        for k in expired:
            del _windows[k]
        if key not in _windows:
            if len(_windows) >= MAX_KEYS:
                raise HTTPException(429, "Too many requests", headers={"Retry-After": str(seconds)})
            _windows[key] = (now + seconds, 0)
        deadline, count = _windows[key]
        if count >= limit:
            raise HTTPException(429, "Too many requests", headers={"Retry-After": str(max(1, int(deadline - now)))})
        _windows[key] = (deadline, count + 1)


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    value = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt),
                           n=2**15, r=8, p=3, maxmem=64*1024*1024)
    return "scrypt-v1$" + salt + "$" + value.hex()


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, salt, _ = encoded.split("$", 2)
        if scheme != "scrypt-v1": return False
        return hmac.compare_digest(password_hash(password, salt), encoded)
    except (ValueError, TypeError):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(response: Response, user_id: int):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with get_db() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        conn.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES (?,?,?)",
                     (token_hash(token),user_id,now+SESSION_SECONDS))
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
                        secure=os.getenv("STUDYAI_INSECURE_HTTP") != "1",
                        samesite="strict", path="/")


def session_user(request: Request) -> int:
    token = request.cookies.get(COOKIE, "")
    if not token or len(token) > 100:
        raise HTTPException(401, "Sign in required")
    with get_db() as conn:
        row = conn.execute("SELECT user_id FROM sessions WHERE token_hash=? AND expires_at>?",
                           (token_hash(token),int(time.time()))).fetchone()
    if not row:
        raise HTTPException(401, "Sign in required")
    return row["user_id"]


def require_user(request: Request) -> int:
    user_id = session_user(request)
    rate_limit(f"user:{user_id}", 120)
    if request.url.path == "/api/questions" and request.method == "POST":
        rate_limit(f"ai:{user_id}", 12)
    if request.url.path.startswith("/api/documents") and request.method == "POST":
        rate_limit(f"ingest:{user_id}", 20)
    return user_id


def is_upload_path(path):
    return path=="/api/documents/upload" or bool(re.fullmatch(r"/api/documents/[0-9]+/replace",path))


class SecurityMiddleware:
    """Limit bytes before parsing, reject cross-origin mutations, send security headers."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        slots = None
        if scope["type"] == "http" and scope["method"] == "POST":
            path=scope.get("path")
            if is_upload_path(path):
                slots=_upload_slots
            elif path in ("/api/auth/register","/api/auth/login"):
                slots=_auth_slots
        if slots is None:
            return await self._dispatch(scope,receive,send)
        if not slots.acquire(blocking=False):
            response=JSONResponse({"detail":"Request capacity reached"},status_code=429,headers={"Retry-After":"5","Cache-Control":"no-store"})
            return await response(scope,receive,send)
        try:
            return await self._dispatch(scope,receive,send)
        finally:
            slots.release()

    async def _dispatch(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.lower(): v for k,v in scope.get("headers", [])}
        path = scope.get("path", "")
        method = scope["method"]
        production = hosted() or os.getenv("STUDYAI_PRODUCTION_PREFLIGHT") == "1"
        async def secured_send(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"content-security-policy", b"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; connect-src 'self'"),
                    (b"cache-control", b"no-store"),
                ]
                if production and scope.get("scheme")=="https":
                    message["headers"].append((b"strict-transport-security",b"max-age=31536000"))
            await send(message)

        async def reject(status, detail, extra=None):
            await JSONResponse({"detail":detail}, status_code=status, headers=extra or {})(scope, receive, secured_send)

        if hosted():
            try:validate()
            except (ValueError, OSError):
                return await reject(503,"Durable storage configuration unavailable")
        if production:
            expected=urlsplit(os.getenv("STUDYAI_ORIGIN","")).netloc.casefold()
            hosts=[value for key,value in scope.get("headers",[]) if key.lower()==b"host"]
            if scope.get("scheme")!="https" or len(hosts)!=1 or hosts[0].decode("latin1").casefold()!=expected or not expected:
                return await reject(400,"Invalid secure request origin")
            if path in ("/docs","/docs/oauth2-redirect","/redoc","/openapi.json"):
                return await reject(404,"Not found")
        if path.startswith("/api/"):
            ip = (scope.get("client") or ("unknown",0))[0]
            try:
                if hosted() and os.getenv("VERCEL")=="1":
                    # Vercel overwrites this header at its ingress. Never trust
                    # client-supplied forwarding headers in the self-hosted mode.
                    try:ip=str(ipaddress.ip_address(headers.get(b"x-vercel-forwarded-for",b"").decode("ascii")))
                    except (ValueError,UnicodeError):ip="unknown"
                def limits():
                    rate_limit(f"ip:{ip}", 240)
                    if path in ("/api/auth/login", "/api/auth/register"):
                        rate_limit(f"auth:{ip}:{path}", 10, 60)
                        rate_limit("auth:global",120,60)
                if hosted():await run_in_threadpool(limits)
                else:limits()
            except HTTPException as exc:
                return await reject(exc.status_code, exc.detail, exc.headers)
            if method not in ("GET","HEAD","OPTIONS"):
                if headers.get(b"x-studyai-request") != b"1":
                    return await reject(403, "Missing request protection header")
                origin = headers.get(b"origin")
                if origin:
                    expected = os.getenv("STUDYAI_ORIGIN") or (scope.get("scheme","http") + "://" + headers.get(b"host",b"").decode("latin1"))
                    if origin.decode("latin1") != expected:
                        return await reject(403, "Cross-origin request rejected")
            if is_upload_path(path) and method=="POST":
                try:
                    await run_in_threadpool(session_user,Request(scope))
                except HTTPException as exc:
                    return await reject(exc.status_code,exc.detail)
            if method in ("POST","PUT","PATCH"):
                limit = (4_400_000 if hosted() else MAX_BODY) if is_upload_path(path) else MAX_JSON
                raw_length = headers.get(b"content-length")
                try:
                    if raw_length is not None and (int(raw_length)<0 or int(raw_length)>limit):
                        return await reject(413,"Request body exceeds limit")
                except ValueError:
                    return await reject(400,"Invalid content length")
                parts=[]; size=0
                while True:
                    msg=await receive()
                    if msg["type"] == "http.disconnect":
                        return
                    chunk=msg.get("body",b"");size+=len(chunk)
                    if size>limit:
                        return await reject(413,"Request body exceeds limit")
                    parts.append(chunk)
                    if not msg.get("more_body",False): break
                body=b"".join(parts);del parts
                sent=False
                original_receive=receive
                async def replay():
                    nonlocal sent
                    if not sent:
                        sent=True
                        return {"type":"http.request","body":body,"more_body":False}
                    return await original_receive()
                receive=replay
        await self.app(scope, receive, secured_send)
