"""Private categorical feedback linked to an owned saved answer."""
import os
import time
from fastapi import HTTPException

RATINGS=("helpful","incorrect","incomplete","irrelevant","incorrect_citation")


def enabled():
    return os.getenv("STUDYAI_ANSWER_FEEDBACK")=="1"


def lookup(conn,user_id,question_id):
    row=conn.execute("""SELECT f.rating,f.updated_at FROM questions q
        LEFT JOIN answer_feedback f ON f.question_id=q.id
        WHERE q.id=? AND q.user_id=?""",(question_id,user_id)).fetchone()
    if not row:
        raise HTTPException(404,"Saved answer unavailable")
    return dict(row)


def save(conn,user_id,question_id,rating):
    now=int(time.time())
    cursor=conn.execute("""INSERT INTO answer_feedback(question_id,rating,updated_at)
        SELECT id,?,? FROM questions WHERE id=? AND user_id=?
        ON CONFLICT(question_id) DO UPDATE SET rating=excluded.rating,updated_at=excluded.updated_at
        WHERE answer_feedback.rating<>excluded.rating""",(rating,now,question_id,user_id))
    return lookup(conn,user_id,question_id)


def withdraw(conn,user_id,question_id):
    lookup(conn,user_id,question_id)
    conn.execute("""DELETE FROM answer_feedback WHERE question_id=? AND EXISTS
        (SELECT 1 FROM questions WHERE id=answer_feedback.question_id AND user_id=?)""",(question_id,user_id))
    return {"rating":None,"updated_at":None}
