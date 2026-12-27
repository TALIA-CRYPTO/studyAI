"""Transactional rate limits shared by every deployed function instance."""
import hashlib
import hmac
import os
import sqlite3
import time
from fastapi import HTTPException

from app.database import get_db


def enforce(key, limit, seconds, max_keys):
    secret = os.environ.get("STUDYAI_RATE_LIMIT_SECRET", "")
    if len(secret) < 32:
        raise HTTPException(503, "Request protection unavailable")
    key_hash = hmac.new(secret.encode(), key.encode(), hashlib.sha256).hexdigest()
    now = int(time.time())
    try:
        with get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM request_windows WHERE expires_at<=?", (now,))
            row = conn.execute("SELECT count,expires_at FROM request_windows WHERE key=?", (key_hash,)).fetchone()
            if not row:
                if conn.execute("SELECT COUNT(*) FROM request_windows").fetchone()[0] >= max_keys:
                    raise HTTPException(429, "Too many requests", headers={"Retry-After":str(seconds)})
                conn.execute("INSERT INTO request_windows(key,expires_at,count) VALUES (?,?,1)",
                             (key_hash,now+seconds))
            elif row["count"] >= limit:
                raise HTTPException(429, "Too many requests", headers={"Retry-After":str(max(1,row["expires_at"]-now))})
            else:
                conn.execute("UPDATE request_windows SET count=count+1 WHERE key=?", (key_hash,))
    except sqlite3.Error:
        raise HTTPException(503, "Request protection unavailable", headers={"Retry-After":"1"}) from None
