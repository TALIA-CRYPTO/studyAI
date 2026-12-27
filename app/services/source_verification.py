"""Verify saved citations against a consistent, caller-owned SQLite snapshot."""
import json
import os
from fastapi import HTTPException
from pydantic import ValidationError
from app.schemas import SourceCitation, SourceVerification, EvidencePassage

CONTEXT_CHARS=400
MAX_QUOTE_CHARS=2000
MAX_PASSAGES=4


def enabled():
    return os.getenv("STUDYAI_SOURCE_VERIFICATION")=="1"


def unavailable():
    return HTTPException(404,"Cited source unavailable")


def verify_source(conn,user_id,question_id,chunk_id):
    question=conn.execute("SELECT answer,sources FROM questions WHERE id=? AND user_id=?",(question_id,user_id)).fetchone()
    if not question:
        raise unavailable()
    try:
        items=json.loads(question["sources"] or "[]")
        if not isinstance(items,list):
            raise ValueError()
        candidates=[SourceCitation.model_validate(item) for item in items]
    except (ValueError,TypeError,ValidationError):
        raise unavailable()
    matches=[c for c in candidates if c.chunk_id==chunk_id]
    if len(matches)!=1:
        raise unavailable()
    citation=matches[0]
    if not 1<=citation.document_id<=2**63-1:
        raise unavailable()
    # Owner check is in the retrieval query, not an after-the-fact filter.
    row=conn.execute("""SELECT c.content,c.page_number,c.chunk_index,d.title,d.id AS document_id
        FROM document_chunks c JOIN documents d ON d.id=c.document_id
        WHERE c.id=? AND c.document_id=? AND d.user_id=?""",
        (chunk_id,citation.document_id,user_id)).fetchone()
    if not row or row["page_number"]!=citation.page_number or row["chunk_index"]!=citation.chunk_index:
        raise unavailable()
    quotes=citation.snippet.splitlines()
    if not 1<=len(quotes)<=MAX_PASSAGES or len(set(quotes))!=len(quotes):
        raise unavailable()
    lines=set(question["answer"].splitlines())
    passages=[]
    for quote in quotes:
        # Historical citations without explicit used evidence are not proof.
        if not quote or len(quote)>MAX_QUOTE_CHARS or f"* {quote} [Source {chunk_id}]" not in lines:
            raise unavailable()
        start=row["content"].find(quote)
        if start<0:
            raise unavailable()
        end=start+len(quote)
        passages.append(EvidencePassage(
            before=row["content"][max(0,start-CONTEXT_CHARS):start],quote=quote,
            after=row["content"][end:end+CONTEXT_CHARS],
            before_truncated=start>CONTEXT_CHARS,
            after_truncated=len(row["content"])>end+CONTEXT_CHARS))
    return SourceVerification(document_id=row["document_id"],document_title=row["title"],
            page_number=row["page_number"],chunk_index=row["chunk_index"],chunk_id=chunk_id,passages=passages)
