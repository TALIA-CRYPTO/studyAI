import json
from typing import List
from fastapi import APIRouter, HTTPException, status, Depends, Query
from app.database import get_db
from app.security import require_user, rate_limit
from app.providers import resolve_provider
from app.schemas import (
    QuestionRequest, QuestionResponse, QuestionHistoryItem, SourceCitation
)
from app.services.search import SearchService
from app.services.ai import AIService

router = APIRouter(prefix="/questions", tags=["questions"])


@router.post("", response_model=QuestionResponse, status_code=status.HTTP_200_OK)
async def ask_question(payload: QuestionRequest, user_id: int = Depends(require_user)):
    """Answers a question using Retrieval-Augmented Generation (RAG) from stored materials."""
    question_text = payload.question.strip()
    if not question_text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Question cannot be empty.")

    with get_db() as conn:
        cursor = conn.cursor()
        provider, api_key = resolve_provider(conn, user_id, payload.provider)
        if provider != "local_simulated":
            rate_limit("cloud:global",60,3600)

        # Retrieve top relevant chunks from knowledge base
        retrieved_chunks = await SearchService.search_chunks(
            conn=conn,
            query=question_text,
            user_id=user_id,
            document_id=payload.document_id,
            category=payload.category,
            top_k=payload.top_k or 4,
            mode="hybrid"
        )

        # Bound per-request context for legacy documents as well as new uploads.
        retrieved_chunks = [dict(c,content=c["content"][:2000]) for c in retrieved_chunks[:6]]

        # Generate AI answer with sources
        answer_text, model_name, confidence = await AIService.answer_question(
            question=question_text,
            retrieved_chunks=retrieved_chunks,
            provider=provider,
            api_key=api_key
        )

        # Format sources
        sources_list = [
            SourceCitation(
                document_id=c["document_id"],
                document_title=c["document_title"],
                chunk_id=c["chunk_id"],
                chunk_index=c["chunk_index"],
                page_number=c["page_number"],
                score=c["score"],
                snippet=c["snippet"]
            )
            for c in retrieved_chunks[:4]
        ]
        sources_json = json.dumps([s.model_dump() for s in sources_list])

        # Save to question history
        cursor.execute(
            """
            INSERT INTO questions (user_id, question, answer, sources, model_used)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, question_text, answer_text, sources_json, model_name)
        )
        question_id = cursor.lastrowid

        cursor.execute("SELECT created_at FROM questions WHERE id = ?", (question_id,))
        row = cursor.fetchone()
        created_at_str = str(row["created_at"]) if row else ""

        return QuestionResponse(
            id=question_id,
            question=question_text,
            answer=answer_text,
            sources=sources_list,
            confidence=confidence,
            model_used=model_name,
            created_at=created_at_str
        )


@router.get("", response_model=List[QuestionHistoryItem])
async def list_question_history(limit: int = Query(50,ge=1,le=100), user_id: int = Depends(require_user)):
    """Retrieves previous questions and their answers in reverse chronological order."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, question, answer, sources, model_used, created_at 
            FROM questions WHERE user_id = ?
            ORDER BY id DESC 
            LIMIT ?
            """,
            (user_id,limit)
        )
        rows = cursor.fetchall()

        history = []
        for r in rows:
            sources_raw = r["sources"]
            sources = []
            if sources_raw:
                try:
                    data = json.loads(sources_raw)
                    sources = [SourceCitation(**item) for item in data]
                except Exception:
                    sources = []

            history.append(QuestionHistoryItem(
                id=r["id"],
                question=r["question"],
                answer=r["answer"],
                sources=sources,
                model_used=r["model_used"] or "StudyAI Engine",
                created_at=str(r["created_at"])
            ))

        return history


@router.delete("/{question_id}", status_code=status.HTTP_200_OK)
async def delete_question(question_id: int, user_id: int = Depends(require_user)):
    """Deletes a single question from history."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM questions WHERE id = ? AND user_id = ?", (question_id,user_id))
        if cursor.rowcount == 0:
            raise HTTPException(404,"Question not found")
        return {"message": "Question deleted successfully", "id": question_id}


@router.delete("", status_code=status.HTTP_200_OK)
async def clear_all_questions(user_id: int = Depends(require_user)):
    """Clears all questions from history."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM questions WHERE user_id = ?",(user_id,))
        return {"message": "All question history cleared successfully"}
