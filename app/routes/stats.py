from app.services import reviews, document_editing, study_dashboard
from typing import Dict, Any
from fastapi import APIRouter, Depends
from app.database import get_db
from app.services.history import current_sources
from app.security import require_user
from app.providers import configured_providers, user_preference
from app.schemas import DashboardStats, DocumentOut, QuestionHistoryItem, SourceCitation, SettingsUpdate

router = APIRouter(tags=["stats_and_settings"])


@router.get("/stats", response_model=DashboardStats)
async def get_dashboard_stats(user_id: int = Depends(require_user)):
    """Returns overview metrics, recent documents, and recent questions for the dashboard."""
    with get_db() as conn:
        conn.execute("BEGIN")
        cursor = conn.cursor()

        # Counts
        cursor.execute("SELECT COUNT(*) AS c FROM documents WHERE user_id=?", (user_id,))
        total_docs = cursor.fetchone()["c"]

        cursor.execute("SELECT COUNT(*) AS c FROM documents WHERE file_type = 'note' AND user_id=?", (user_id,))
        total_notes = cursor.fetchone()["c"]

        cursor.execute("SELECT COUNT(*) AS c FROM document_chunks c JOIN documents d ON d.id=c.document_id WHERE d.user_id=?", (user_id,))
        total_chunks = cursor.fetchone()["c"]

        cursor.execute("SELECT COUNT(*) AS c FROM questions WHERE user_id=?", (user_id,))
        total_questions = cursor.fetchone()["c"]

        # Categories
        cursor.execute("SELECT DISTINCT category FROM documents WHERE category IS NOT NULL AND category != '' AND user_id=?", (user_id,))
        categories = [r["category"] for r in cursor.fetchall()]
        if not categories:
            categories = ["Computer Science", "Database Systems", "Programming", "General"]

        # Recent documents
        cursor.execute("""
            SELECT d.*, COUNT(c.id) AS chunk_count 
            FROM documents d
            LEFT JOIN document_chunks c ON d.id = c.document_id
            WHERE d.user_id=?
            GROUP BY d.id
            ORDER BY d.id DESC
            LIMIT 5
        """,(user_id,))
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
        cursor.execute("SELECT * FROM questions WHERE user_id=? ORDER BY id DESC LIMIT 5",(user_id,))
        q_rows = cursor.fetchall()
        recent_qs = []
        for qr in q_rows:
            sources = current_sources(conn,user_id,qr["sources"])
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
            recent_questions=recent_qs,
            study_dashboard=study_dashboard.build(conn,user_id,total_docs,total_questions) if study_dashboard.enabled() else None
        )


@router.get("/settings")
async def get_settings(user_id: int = Depends(require_user)):
    available = configured_providers()
    with get_db() as conn:
        return {
            "gemini_api_key_configured": "gemini" in available,
            "openai_api_key_configured": "openai" in available,
            "default_provider": user_preference(conn,user_id),
            "spaced_repetition_enabled": reviews.enabled(),
            "document_editing_enabled": document_editing.enabled()
        }


@router.post("/settings")
async def update_settings(payload: SettingsUpdate, user_id: int = Depends(require_user)):
    with get_db() as conn:
        conn.execute("INSERT INTO user_settings(user_id,default_provider) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET default_provider=excluded.default_provider",
                     (user_id,payload.default_provider))
    return {"message":"Settings updated successfully"}
