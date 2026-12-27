"""Offline, source-grounded flashcards and deterministic spaced-repetition scheduling."""
import hashlib
import json
import math
import os
import time
from fastapi import HTTPException
from app.database import get_db
from app.services.ai import AIService
from app.services.text_relevance import sentences
from app.services.source_verification import CONTEXT_CHARS, MAX_QUOTE_CHARS

DAY=86400
MAX_INTERVAL_DAYS=365

# All externally reachable reads are joined to the current owner and live source.
OWNED=""" FROM review_cards r JOIN document_chunks c ON c.id=r.chunk_id
    JOIN documents d ON d.id=c.document_id WHERE d.user_id=? AND instr(c.content,r.answer)>0"""
CARD_COLUMNS="""r.id,r.question,c.document_id,d.title AS document_title,COALESCE(d.category,'General') AS category,
    c.id AS chunk_id,c.page_number,c.chunk_index,r.due_at,r.interval_days,r.review_count AS revision,
    r.last_rating,r.last_review_at"""
AGG="""COUNT(*) AS total,COALESCE(SUM(r.due_at<=?),0) AS due,
    COALESCE(SUM(r.review_count>0),0) AS reviewed,
    COALESCE(SUM(r.last_review_at>=?),0) AS reviewed_today,
    COALESCE(SUM(r.last_rating IN ('again','hard')),0) AS difficult"""


def enabled():
    return os.getenv("STUDYAI_SPACED_REPETITION")=="1"


def now():
    return int(time.time())


def unavailable():
    return HTTPException(404,"Review resource unavailable")


def schedule(previous_days,rating,timestamp):
    """Deterministic, bounded UTC schedule; not a trained memory model."""
    if rating=="again":
        return 0,timestamp+600
    if rating=="hard":
        days=1 if previous_days==0 else math.ceil(previous_days*1.2)
    elif rating=="good":
        days=1 if previous_days==0 else max(3,previous_days*2)
    elif rating=="easy":
        days=max(4,previous_days*3)
    else:
        raise ValueError("Unknown rating")
    days=min(MAX_INTERVAL_DAYS,days)
    return days,timestamp+days*DAY


def generate_deck(user_id,document_id):
    # Read and generate without a write lock; never call an external model.
    with get_db() as conn:
        conn.execute("BEGIN")
        doc=conn.execute("SELECT title FROM documents WHERE id=? AND user_id=?",(document_id,user_id)).fetchone()
        if not doc:raise unavailable()
        chunks=[dict(row) for row in conn.execute("""SELECT c.id AS chunk_id,c.content,c.page_number,c.chunk_index
            FROM document_chunks c JOIN documents d ON d.id=c.document_id
            WHERE d.id=? AND d.user_id=? ORDER BY c.chunk_index,c.id""",(document_id,user_id))]
        title=doc["title"]
    cards=AIService.generate_flashcards(title,chunks)
    # Find the original exact sentence, not a synthetic answer or metadata match.
    pending={card["answer"]:card for card in cards if 0<len(card["answer"])<=MAX_QUOTE_CHARS and 0<len(card["question"])<=255}
    proposed=[]
    for c in chunks:
        if not pending:break
        for quote in sentences(c["content"]):
            card=pending.pop(quote,None)
            if card:
                fingerprint=hashlib.sha256(json.dumps([card["question"],quote],ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
                proposed.append((c["chunk_id"],fingerprint,card["question"],quote))
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM documents WHERE id=? AND user_id=?",(document_id,user_id)).fetchone():
            raise unavailable()
        created=0
        for chunk_id,fingerprint,question,answer in proposed:
            # Revalidate ownership and exact text after the read snapshot.
            if not conn.execute("""SELECT 1 FROM document_chunks c JOIN documents d ON d.id=c.document_id
                    WHERE c.id=? AND d.id=? AND d.user_id=? AND instr(c.content,?)>0""",
                    (chunk_id,document_id,user_id,answer)).fetchone():
                raise HTTPException(409,"Document changed. Generate cards again.")
            cursor=conn.execute("""INSERT INTO review_cards(chunk_id,fingerprint,question,answer,due_at)
                SELECT c.id,?,?,?,? FROM document_chunks c JOIN documents d ON d.id=c.document_id
                WHERE c.id=? AND d.id=? AND d.user_id=? AND instr(c.content,?)>0
                AND NOT EXISTS(SELECT 1 FROM review_cards old JOIN document_chunks oc ON oc.id=old.chunk_id
                    WHERE oc.document_id=d.id AND old.fingerprint=? AND instr(oc.content,old.answer)>0)
                ON CONFLICT(chunk_id,fingerprint) DO NOTHING""",
                (fingerprint,question,answer,now(),chunk_id,document_id,user_id,answer,fingerprint))
            created+=cursor.rowcount
        total=conn.execute("SELECT COUNT(*)"+OWNED+" AND c.document_id=?",(user_id,document_id)).fetchone()[0]
        return {"document_id":document_id,"created":created,"existing":len(proposed)-created,"total":total}


def due_cards(conn,user_id,limit):
    timestamp=now()
    rows=conn.execute("SELECT "+CARD_COLUMNS+OWNED+" AND r.due_at<=? ORDER BY r.due_at,r.id LIMIT ?",
                     (user_id,timestamp,limit)).fetchall()
    return {"cards":[dict(row) for row in rows],"as_of":timestamp}


def card_detail(conn,user_id,card_id):
    row=conn.execute("SELECT "+CARD_COLUMNS+",r.answer,c.content"+OWNED+" AND r.id=?",(user_id,card_id)).fetchone()
    if not row:raise unavailable()
    result=dict(row)
    content=result.pop("content")
    quote=result["answer"]
    start=content.find(quote);end=start+len(quote)
    result["source"]={key:result[key] for key in ("document_id","document_title","chunk_id","chunk_index","page_number")}
    result["source"]["passages"]=[{"before":content[max(0,start-CONTEXT_CHARS):start],"quote":quote,
        "after":content[end:end+CONTEXT_CHARS],"before_truncated":start>CONTEXT_CHARS,
        "after_truncated":len(content)>end+CONTEXT_CHARS}]
    return result


def grade(conn,user_id,card_id,rating,revision):
    timestamp=now()
    row=conn.execute("SELECT r.interval_days,r.review_count,r.due_at"+OWNED+" AND r.id=?",(user_id,card_id)).fetchone()
    if not row:raise unavailable()
    if revision!=row["review_count"] or row["due_at"]>timestamp:
        raise HTTPException(409,"Card is no longer due or has changed. Refresh your review queue.")
    days,due_at=schedule(row["interval_days"],rating,timestamp)
    cursor=conn.execute("""UPDATE review_cards SET interval_days=?,due_at=?,review_count=review_count+1,
        last_rating=?,last_review_at=? WHERE id=? AND review_count=? AND due_at<=?
        AND EXISTS(SELECT 1 FROM document_chunks c JOIN documents d ON d.id=c.document_id
            WHERE c.id=review_cards.chunk_id AND d.user_id=? AND instr(c.content,review_cards.answer)>0)""",
        (days,due_at,rating,timestamp,card_id,revision,timestamp,user_id))
    if cursor.rowcount!=1:
        raise HTTPException(409,"Card changed. Refresh your review queue.")
    return {"id":card_id,"rating":rating,"due_at":due_at,"interval_days":days,"revision":revision+1,"reviewed_at":timestamp}


def overview(conn,user_id):
    timestamp=now();day_start=timestamp//DAY*DAY
    total=dict(conn.execute("SELECT "+AGG+OWNED,(timestamp,day_start,user_id)).fetchone())
    subjects=[dict(r) for r in conn.execute("SELECT COALESCE(d.category,'General') AS category,"+AGG+OWNED+
        " GROUP BY COALESCE(d.category,'General') ORDER BY due DESC,difficult DESC,category LIMIT 50",(timestamp,day_start,user_id))]
    subject_count=conn.execute("SELECT COUNT(DISTINCT COALESCE(d.category,'General'))"+OWNED,(user_id,)).fetchone()[0]
    return dict(total,subjects=subjects,subject_count=subject_count,as_of=timestamp)
