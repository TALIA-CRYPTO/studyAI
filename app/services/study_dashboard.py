"""Private snapshot of study activity. No analytics export or inferred mastery."""
import os
from app.services import reviews, feedback


def enabled():
    return os.getenv("STUDYAI_PERSONAL_DASHBOARD")=="1"


def build(conn,user_id,total_documents,total_questions):
    progress=reviews.overview(conn,user_id) if reviews.enabled() else None
    recent_reviews=[]
    if progress is not None:
        recent_reviews=[dict(r) for r in conn.execute(
            "SELECT r.id,r.question,COALESCE(d.category,'General') AS category,r.last_review_at,r.last_rating"
            +reviews.OWNED+" AND r.last_review_at IS NOT NULL ORDER BY r.last_review_at DESC,r.id DESC LIMIT 5",(user_id,))]
    counts=None;recent_feedback=[]
    if feedback.enabled():
        counts={rating:0 for rating in feedback.RATINGS}
        for row in conn.execute("""SELECT f.rating,COUNT(*) AS n FROM answer_feedback f JOIN questions q ON q.id=f.question_id
            WHERE q.user_id=? GROUP BY f.rating""",(user_id,)):
            counts[row["rating"]]=row["n"]
        recent_feedback=[dict(row) for row in conn.execute("""SELECT q.id AS question_id,q.question,f.rating,f.updated_at
            FROM answer_feedback f JOIN questions q ON q.id=f.question_id WHERE q.user_id=?
            ORDER BY f.updated_at DESC,q.id DESC LIMIT 5""",(user_id,))]
    if progress and progress["due"]:action="review_due"
    elif progress and progress["difficult"]:action="practice_subject"
    elif counts and any(counts[k] for k in counts if k!="helpful"):action="revisit_feedback"
    elif not total_documents:action="add_document"
    elif progress is not None and not progress["total"]:action="create_deck"
    elif not total_questions:action="ask_question"
    else:action="continue_studying"
    return {"reviews":progress,"recent_reviews":recent_reviews,"feedback_counts":counts,
            "recent_feedback":recent_feedback,"recommended_action":action}
