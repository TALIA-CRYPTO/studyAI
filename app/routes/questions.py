import json
from typing import List
from fastapi import APIRouter, HTTPException, status
from app.database import get_db
from app.schemas import (
    QuestionRequest, QuestionResponse, QuestionHistoryItem, SourceCitation
)
from app.services.search import SearchService
from app.services.ai import AIService

router = APIRouter(prefix="/questions", tags=["questions"])


@router.post("", response_model=QuestionResponse, status_code=status.HTTP_200_OK)
async def ask_question(payload: QuestionRequest):
    """Answers a question using Retrieval-Augmented Generation (RAG) from stored materials."""
    question_text = payload.question.strip()
    if not question_text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Question cannot be empty.")

    with get_db() as conn:
        # Check if user has stored API keys in settings table
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM settings WHERE key = ?", ("gemini_api_key",))
        stored_gemini_key = cursor.fetchone()
        cursor.execute("SELECT value FROM settings WHERE key = ?", ("openai_api_key",))
        stored_openai_key = cursor.fetchone()

        api_key = payload.api_key
        if not api_key:
            if payload.provider == "gemini" and stored_gemini_key:
                api_key = stored_gemini_key["value"]
            elif payload.provider == "openai" and stored_openai_key:
                api_key = stored_openai_key["value"]
            elif payload.provider == "auto":
                if stored_gemini_key and stored_gemini_key["value"]:
                    api_key = stored_gemini_key["value"]
                    payload.provider = "gemini"
                elif stored_openai_key and stored_openai_key["value"]:
                    api_key = stored_openai_key["value"]
                    payload.provider = "openai"

        # Retrieve top relevant chunks from knowledge base
        retrieved_chunks = await SearchService.search_chunks(
            conn=conn,
            query=question_text,
            document_id=payload.document_id,
            category=payload.category,
            top_k=payload.top_k or 4,
            mode="hybrid"
        )

        # Generate AI answer with sources
        answer_text, model_name, confidence = await AIService.answer_question(
            question=question_text,
            retrieved_chunks=retrieved_chunks,
            provider=payload.provider or "auto",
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
            VALUES (1, ?, ?, ?, ?)
            """,
            (question_text, answer_text, sources_json, model_name)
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
async def list_question_history(limit: int = 50):
    """Retrieves previous questions and their answers in reverse chronological order."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, question, answer, sources, model_used, created_at 
            FROM questions 
            ORDER BY id DESC 
            LIMIT ?
            """,
            (limit,)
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
async def delete_question(question_id: int):
    """Deletes a single question from history."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM questions WHERE id = ?", (question_id,))
        return {"message": "Question deleted successfully", "id": question_id}


@router.delete("", status_code=status.HTTP_200_OK)
async def clear_all_questions():
    """Clears all questions from history."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM questions")
        return {"message": "All question history cleared successfully"}
