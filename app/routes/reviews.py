"""Owner-scoped spaced repetition endpoints; opt-in, no model or cloud dependency."""
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from app.database import get_db
from app.security import require_user, rate_limit
from app.schemas import ReviewDeckResult, ReviewDue, ReviewCardDetail, ReviewGradeUpdate, ReviewGradeOut, ReviewOverview
from app.services import reviews

router=APIRouter(prefix="/reviews",tags=["reviews"])


def review_user(user_id: int = Depends(require_user)):
    if not reviews.enabled():
        raise HTTPException(404,"Spaced repetition unavailable")
    return user_id


@router.post("/documents/{document_id}",response_model=ReviewDeckResult)
def create_deck(document_id: int = Path(...,ge=1,le=2**63-1),user_id: int = Depends(review_user)):
    rate_limit(f"review_generate:{user_id}",10)
    return reviews.generate_deck(user_id,document_id)


@router.get("/due",response_model=ReviewDue)
def list_due(limit: int = Query(20,ge=1,le=30),user_id: int = Depends(review_user)):
    with get_db() as conn:
        return reviews.due_cards(conn,user_id,limit)


@router.get("/overview",response_model=ReviewOverview)
def get_overview(user_id: int = Depends(review_user)):
    with get_db() as conn:
        conn.execute("BEGIN")
        return reviews.overview(conn,user_id)


@router.get("/cards/{card_id}",response_model=ReviewCardDetail)
def get_card(card_id: int = Path(...,ge=1,le=2**63-1),user_id: int = Depends(review_user)):
    with get_db() as conn:
        return reviews.card_detail(conn,user_id,card_id)


@router.post("/cards/{card_id}/grade",response_model=ReviewGradeOut)
def grade_card(payload: ReviewGradeUpdate,card_id: int = Path(...,ge=1,le=2**63-1),user_id: int = Depends(review_user)):
    rate_limit(f"review_grade:{user_id}",60)
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return reviews.grade(conn,user_id,card_id,payload.rating,payload.revision)
