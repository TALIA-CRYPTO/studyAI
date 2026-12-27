import json
from typing import List
from fastapi import APIRouter, HTTPException, status, Depends, Query, Path
from app.database import get_db
from app.monitoring import metrics
from app.security import require_user, rate_limit
from app.providers import resolve_provider
from app.schemas import (
    QuestionRequest, QuestionResponse, QuestionHistoryItem, SourceCitation, SourceVerification, FeedbackUpdate, FeedbackOut
)
from app.services.search import SearchService
from app.services.ai import AIService
from app.services.history import current_sources
from app.services import feedback
from app.services.source_verification import enabled as verification_enabled, verify_source, unavailable

router = APIRouter(prefix="/questions", tags=["questions"])


@router.post("", response_model=QuestionResponse, status_code=status.HTTP_200_OK)
async def ask_question(payload: QuestionRequest, user_id: int = Depends(require_user)):
    """Answers a question using Retrieval-Augmented Generation (RAG) from stored materials."""
    question_text = payload.question.strip()
    if not question_text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Question cannot be empty.")

    # Release SQLite before awaiting a potentially slow external provider.
    with get_db() as conn:
        provider, api_key = resolve_provider(conn,user_id,payload.provider)
        if provider != "local_simulated":
            rate_limit("cloud:global",60,3600)
        with metrics.timer("retrieval"):
            retrieved_chunks = await SearchService.search_chunks(
                conn=conn,query=question_text,user_id=user_id,
                document_id=payload.document_id,category=payload.category,
                top_k=payload.top_k,mode="hybrid")

    with metrics.timer("answer_generation"):
        result=await AIService.answer_question(question_text,retrieved_chunks,provider,api_key)

    with get_db() as conn:
        # Revalidate evidence under the write lock: a document may have been
        # deleted or changed while generation was running.
        conn.execute("BEGIN IMMEDIATE")
        evidence=result.evidence
        for item in evidence:
            row=conn.execute("""SELECT c.content,c.chunk_index,c.page_number,d.title FROM document_chunks c
                JOIN documents d ON d.id=c.document_id
                WHERE c.id=? AND d.user_id=? AND c.document_id=?""",
                (item.chunk["chunk_id"],user_id,item.chunk["document_id"])).fetchone()
            if not row or item.quote not in row["content"] or (item.chunk["chunk_index"],item.chunk["page_number"])!=(row["chunk_index"],row["page_number"]):
                evidence=[]
                break
            item.chunk["document_title"]=row["title"]
        answer=AIService.render_evidence(evidence, result.conflict and bool(evidence))
        unique={}
        for item in evidence:
            c=item.chunk
            if c["chunk_id"] not in unique:
                unique[c["chunk_id"]]=SourceCitation(
                    document_id=c["document_id"],document_title=c["document_title"],
                    chunk_id=c["chunk_id"],chunk_index=c["chunk_index"],
                    page_number=c["page_number"],score=c["score"],snippet=item.quote)
            elif item.quote not in unique[c["chunk_id"]].snippet.splitlines():
                unique[c["chunk_id"]].snippet += "\n"+item.quote
        sources=list(unique.values())
        cursor=conn.execute("""INSERT INTO questions(user_id,question,answer,sources,model_used)
            VALUES(?,?,?,?,?)""",(user_id,question_text,answer,
            json.dumps([source.model_dump() for source in sources]),result.model))
        question_id=cursor.lastrowid
        row=conn.execute("SELECT created_at FROM questions WHERE id=? AND user_id=?",(question_id,user_id)).fetchone()
        response=QuestionResponse(
            id=question_id,question=question_text,answer=answer,sources=sources,
            source_verification_enabled=verification_enabled(),
            feedback_enabled=feedback.enabled(),
            confidence=round(max((s.score for s in sources),default=0.0),2),
            model_used=result.model,created_at=str(row["created_at"]))
    metrics.increment("answers")
    if not sources:
        metrics.increment("abstentions")
    return response


@router.get("", response_model=List[QuestionHistoryItem])
async def list_question_history(limit: int = Query(50,ge=1,le=100), user_id: int = Depends(require_user)):
    """Retrieves previous questions and their answers in reverse chronological order."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT q.id, q.question, q.answer, q.sources, q.model_used, q.created_at, f.rating
            FROM questions q LEFT JOIN answer_feedback f ON f.question_id=q.id WHERE q.user_id = ?
            ORDER BY q.id DESC
            LIMIT ?
            """,
            (user_id,limit)
        )
        rows = cursor.fetchall()

        history = []
        for r in rows:
            sources = current_sources(conn,user_id,r["sources"])

            history.append(QuestionHistoryItem(
                id=r["id"],
                question=r["question"],
                answer=r["answer"],
                sources=sources,
                source_verification_enabled=verification_enabled(),
                feedback_enabled=feedback.enabled(),
                feedback=r["rating"] if feedback.enabled() else None,
                model_used=r["model_used"] or "StudyAI Engine",
                created_at=str(r["created_at"])
            ))

        return history


@router.get("/{question_id}/sources/{chunk_id}", response_model=SourceVerification)
def inspect_source(question_id: int = Path(...,ge=1,le=2**63-1),
                   chunk_id: int = Path(...,ge=1,le=2**63-1),
                   user_id: int = Depends(require_user)):
    if not verification_enabled():
        raise unavailable()
    with get_db() as conn:
        # One read snapshot covers the history record and its source.
        conn.execute("BEGIN")
        return verify_source(conn,user_id,question_id,chunk_id)


@router.get("/{question_id}/feedback",response_model=FeedbackOut)
def get_feedback(question_id: int = Path(...,ge=1,le=2**63-1), user_id: int = Depends(require_user)):
    if not feedback.enabled():
        raise HTTPException(404,"Feedback unavailable")
    with get_db() as conn:
        return feedback.lookup(conn,user_id,question_id)


@router.put("/{question_id}/feedback",response_model=FeedbackOut)
def put_feedback(payload: FeedbackUpdate, question_id: int = Path(...,ge=1,le=2**63-1), user_id: int = Depends(require_user)):
    if not feedback.enabled():
        raise HTTPException(404,"Feedback unavailable")
    rate_limit(f"feedback:{user_id}",30)
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return feedback.save(conn,user_id,question_id,payload.rating)


@router.delete("/{question_id}/feedback",response_model=FeedbackOut)
def delete_feedback(question_id: int = Path(...,ge=1,le=2**63-1), user_id: int = Depends(require_user)):
    if not feedback.enabled():
        raise HTTPException(404,"Feedback unavailable")
    rate_limit(f"feedback:{user_id}",30)
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return feedback.withdraw(conn,user_id,question_id)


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
