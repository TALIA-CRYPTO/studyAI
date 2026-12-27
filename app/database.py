import os
import sqlite3
from typing import Generator
from contextlib import contextmanager
from app.services.cloud_config import hosted

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.abspath(os.getenv("STUDYAI_DATA_DIR",os.path.join(BASE_DIR, "data")))
UPLOADS_DIR = os.path.join(DATA_DIR, "uploads")
DB_PATH = os.path.join(DATA_DIR, "studyai.db")

if not hosted():
    os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)
    os.makedirs(UPLOADS_DIR, mode=0o700, exist_ok=True)


def get_db_connection() -> sqlite3.Connection:
    """Creates and returns a SQLite connection with Row factory enabled."""
    if hosted():
        from app.services.turso_db import connect
        return connect()
    conn = sqlite3.connect(DB_PATH, timeout=3.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


class CommitUncertain(sqlite3.OperationalError):
    """Remote commit acknowledgement failed; the transaction may be durable."""


@contextmanager
def get_db():
    """Context manager for database connections."""
    conn = get_db_connection()
    try:
        yield conn
        try:conn.commit()
        except sqlite3.Error:
            if hosted():raise CommitUncertain("Remote commit outcome uncertain") from None
            raise
    except Exception:
        try:conn.rollback()
        except sqlite3.Error:pass
        raise
    finally:
        try:conn.close()
        except sqlite3.Error:pass


def init_db():
    """Initializes the SQLite database tables and indexes."""
    with get_db() as conn:
        if not hosted():
            conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()

        # Documents table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER DEFAULT 1,
                title TEXT NOT NULL,
                filename TEXT,
                file_type TEXT NOT NULL,
                category TEXT DEFAULT 'General',
                tags TEXT DEFAULT '',
                file_path TEXT,
                char_count INTEGER DEFAULT 0,
                word_count INTEGER DEFAULT 0,
                content_hash TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)

        # Phase 4D: optimistic document revisions, no existing content rewritten.
        if "revision" not in {r["name"] for r in conn.execute("PRAGMA table_info(documents)")}:
            conn.execute("ALTER TABLE documents ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")

        # Document Chunks table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS document_chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                chunk_index INTEGER NOT NULL,
                page_number INTEGER DEFAULT 1,
                content TEXT NOT NULL,
                char_count INTEGER DEFAULT 0,
                embedding TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (document_id) REFERENCES documents (id) ON DELETE CASCADE
            );
        """)

        # Questions History table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER DEFAULT 1,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                sources TEXT DEFAULT '[]',
                model_used TEXT DEFAULT 'StudyAI Engine',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)

        # App Settings table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
        """)

        # Additive migration: legacy rows and global settings are preserved but
        # are not accessible to newly registered accounts.
        cursor.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL
        )""")
        cursor.execute("""CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at INTEGER NOT NULL
        )""")
        cursor.execute("""CREATE TABLE IF NOT EXISTS user_settings (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            default_provider TEXT NOT NULL DEFAULT 'local_simulated'
        )""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_documents_owner ON documents(user_id,id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_questions_owner ON questions(user_id,id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions(expires_at)")

        # Phase 4C additive migration; no history content copied or rewritten.
        cursor.execute("""CREATE TABLE IF NOT EXISTS answer_feedback (
            question_id INTEGER PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
            rating TEXT NOT NULL CHECK(rating IN ('helpful','incorrect','incomplete','irrelevant','incorrect_citation')),
            updated_at INTEGER NOT NULL CHECK(updated_at>=0)
        )""")

        cursor.execute("""CREATE TABLE IF NOT EXISTS review_cards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chunk_id INTEGER NOT NULL REFERENCES document_chunks(id) ON DELETE CASCADE,
            fingerprint TEXT NOT NULL CHECK(length(fingerprint)=64),
            question TEXT NOT NULL CHECK(length(question) BETWEEN 1 AND 255),
            answer TEXT NOT NULL CHECK(length(answer) BETWEEN 1 AND 2000),
            due_at INTEGER NOT NULL CHECK(due_at>=0),
            interval_days INTEGER NOT NULL DEFAULT 0 CHECK(interval_days BETWEEN 0 AND 365),
            review_count INTEGER NOT NULL DEFAULT 0 CHECK(review_count>=0),
            last_review_at INTEGER,
            last_rating TEXT CHECK(last_rating IN ('again','hard','good','easy')),
            UNIQUE(chunk_id,fingerprint)
        )""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_review_cards_due ON review_cards(due_at,id)")

        # Shared bounded rate windows (only used by the hosted profile).
        cursor.execute("""CREATE TABLE IF NOT EXISTS request_windows (
            key TEXT PRIMARY KEY, expires_at INTEGER NOT NULL, count INTEGER NOT NULL
        )""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_request_windows_expiry ON request_windows(expires_at)")

        # Create indexes for fast lookup and search
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_chunks_doc_id ON document_chunks(document_id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_docs_category ON documents(category);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_questions_created ON questions(created_at DESC);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_docs_content_hash ON documents(content_hash);")

        conn.commit()
