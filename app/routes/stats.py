import json
from typing import Dict, Any
from fastapi import APIRouter
from app.database import get_db
from app.schemas import DashboardStats, DocumentOut, QuestionHistoryItem, SourceCitation, SettingsUpdate

router = APIRouter(tags=["stats_and_settings"])


@router.get("/stats", response_model=DashboardStats)
async def get_dashboard_stats():
    """Returns overview metrics, recent documents, and recent questions for the dashboard."""
    with get_db() as conn:
        cursor = conn.cursor()

        # Counts
        cursor.execute("SELECT COUNT(*) AS c FROM documents")
        total_docs = cursor.fetchone()["c"]

        cursor.execute("SELECT COUNT(*) AS c FROM documents WHERE file_type = 'note'")
        total_notes = cursor.fetchone()["c"]

        cursor.execute("SELECT COUNT(*) AS c FROM document_chunks")
        total_chunks = cursor.fetchone()["c"]

        cursor.execute("SELECT COUNT(*) AS c FROM questions")
        total_questions = cursor.fetchone()["c"]

        # Categories
        cursor.execute("SELECT DISTINCT category FROM documents WHERE category IS NOT NULL AND category != ''")
        categories = [r["category"] for r in cursor.fetchall()]
        if not categories:
            categories = ["Computer Science", "Database Systems", "Programming", "General"]

        # Recent documents
        cursor.execute("""
            SELECT d.*, COUNT(c.id) AS chunk_count 
            FROM documents d
            LEFT JOIN document_chunks c ON d.id = c.document_id
            GROUP BY d.id
            ORDER BY d.id DESC
            LIMIT 5
        """)
        doc_rows = cursor.fetchall()
        recent_docs = [
            DocumentOut(
                id=r["id"],
                title=r["title"],
                filename=r["filename"],
                file_type=r["file_type"],
                category=r["category"],
                tags=r["tags"],
                char_count=r["char_count"],
                word_count=r["word_count"],
                chunk_count=r["chunk_count"],
                created_at=str(r["created_at"])
            )
            for r in doc_rows
        ]

        # Recent questions
        cursor.execute("SELECT * FROM questions ORDER BY id DESC LIMIT 5")
        q_rows = cursor.fetchall()
        recent_qs = []
        for qr in q_rows:
            sources = []
            if qr["sources"]:
                try:
                    sources = [SourceCitation(**item) for item in json.loads(qr["sources"])]
                except Exception:
                    pass
            recent_qs.append(QuestionHistoryItem(
                id=qr["id"],
                question=qr["question"],
                answer=qr["answer"],
                sources=sources,
                model_used=qr["model_used"] or "StudyAI Engine",
                created_at=str(qr["created_at"])
            ))

        return DashboardStats(
            total_documents=total_docs,
            total_notes=total_notes,
            total_chunks=total_chunks,
            total_questions=total_questions,
            categories=categories,
            recent_documents=recent_docs,
            recent_questions=recent_qs
        )


@router.get("/settings")
async def get_settings():
    """Retrieves current application settings with masked API keys."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT key, value FROM settings")
        rows = cursor.fetchall()
        settings = {r["key"]: r["value"] for r in rows}

        gemini_key = settings.get("gemini_api_key", "")
        openai_key = settings.get("openai_api_key", "")

        return {
            "gemini_api_key_configured": bool(gemini_key),
            "gemini_api_key_masked": (gemini_key[:4] + "..." + gemini_key[-4:]) if len(gemini_key) > 8 else ("Set" if gemini_key else "Not set"),
            "openai_api_key_configured": bool(openai_key),
            "openai_api_key_masked": (openai_key[:4] + "..." + openai_key[-4:]) if len(openai_key) > 8 else ("Set" if openai_key else "Not set"),
            "default_provider": settings.get("default_provider", "auto")
        }


@router.post("/settings")
async def update_settings(payload: SettingsUpdate):
    """Updates API keys and application preferences."""
    with get_db() as conn:
        cursor = conn.cursor()
        if payload.gemini_api_key is not None:
            cursor.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('gemini_api_key', ?)",
                (payload.gemini_api_key.strip(),)
            )
        if payload.openai_api_key is not None:
            cursor.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('openai_api_key', ?)",
                (payload.openai_api_key.strip(),)
            )
        if payload.default_provider is not None:
            cursor.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('default_provider', ?)",
                (payload.default_provider.strip(),)
            )
        return {"message": "Settings updated successfully"}
