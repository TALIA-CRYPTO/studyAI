from typing import List, Optional, Any, Literal
from pydantic import BaseModel, Field, ConfigDict, field_validator


# --- Document Schemas ---

class NoteCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    content: str = Field(..., min_length=1, max_length=200_000)
    category: Optional[str] = Field("General",max_length=100)
    tags: Optional[str] = Field("",max_length=500)

    @field_validator("title")
    @classmethod
    def nonblank_title(cls,v):
        if not v.strip(): raise ValueError("Title must not be blank")
        return v.strip()


class DocumentChunkOut(BaseModel):
    id: int
    document_id: int
    chunk_index: int
    page_number: int
    content: str
    char_count: int
    created_at: str


class DocumentOut(BaseModel):
    id: int
    title: str
    filename: Optional[str] = None
    file_type: str
    category: str
    tags: str
    char_count: int
    word_count: int
    chunk_count: Optional[int] = 0
    created_at: str


class DocumentDetail(DocumentOut):
    editing_enabled: bool = False
    chunks: List[DocumentChunkOut] = []


# --- Search Schemas ---

class SearchResultItem(BaseModel):
    chunk_id: int
    document_id: int
    document_title: str
    category: str
    tags: str
    page_number: int
    chunk_index: int
    snippet: str
    score: float
    lexical_score: float
    semantic_score: float


class SearchResponse(BaseModel):
    query: str
    total_results: int
    results: List[SearchResultItem]


# --- AI & Question Schemas ---

Provider = Literal["auto","gemini","openai","local_simulated"]


class QuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(..., min_length=2, max_length=4000)
    document_id: Optional[int] = Field(None, ge=1)
    category: Optional[str] = Field(None,max_length=100)
    top_k: int = Field(4,ge=1,le=6)
    provider: Optional[Provider] = None


class SourceCitation(BaseModel):
    document_id: int
    document_title: str
    chunk_id: int
    chunk_index: int
    page_number: int
    score: float
    snippet: str


class EvidencePassage(BaseModel):
    before: str
    quote: str
    after: str
    before_truncated: bool
    after_truncated: bool


class SourceVerification(BaseModel):
    document_id: int
    document_title: str
    chunk_id: int
    chunk_index: int
    page_number: int
    passages: List[EvidencePassage]


FeedbackRating = Literal["helpful","incorrect","incomplete","irrelevant","incorrect_citation"]


class FeedbackUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: FeedbackRating


class FeedbackOut(BaseModel):
    rating: Optional[FeedbackRating] = None
    updated_at: Optional[int] = None


class QuestionResponse(BaseModel):
    id: Optional[int] = None
    question: str
    answer: str
    sources: List[SourceCitation]
    confidence: float
    source_verification_enabled: bool = False
    feedback_enabled: bool = False
    feedback: Optional[FeedbackRating] = None
    model_used: str
    created_at: Optional[str] = None


class QuestionHistoryItem(BaseModel):
    id: int
    question: str
    answer: str
    sources: List[SourceCitation]
    model_used: str
    created_at: str
    source_verification_enabled: bool = False
    feedback_enabled: bool = False
    feedback: Optional[FeedbackRating] = None


# --- Study Tools Schemas ---

class SummaryResponse(BaseModel):
    document_id: int
    title: str
    summary: str
    key_points: List[str]


class FlashcardItem(BaseModel):
    question: str
    answer: str
    hint: Optional[str] = None


class FlashcardResponse(BaseModel):
    document_id: int
    title: str
    flashcards: List[FlashcardItem]


ReviewRating = Literal["again","hard","good","easy"]


class ReviewCard(BaseModel):
    id: int
    question: str
    document_id: int
    document_title: str
    category: str
    chunk_id: int
    page_number: int
    chunk_index: int
    due_at: int
    interval_days: int
    revision: int
    last_rating: Optional[ReviewRating] = None
    last_review_at: Optional[int] = None


class ReviewCardDetail(ReviewCard):
    answer: str
    source: SourceVerification


class ReviewDue(BaseModel):
    cards: List[ReviewCard]
    as_of: int


class ReviewDeckResult(BaseModel):
    document_id: int
    created: int
    existing: int
    total: int


class ReviewGradeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: ReviewRating
    revision: int = Field(ge=0,le=2**63-2,strict=True)


class ReviewGradeOut(BaseModel):
    id: int
    rating: ReviewRating
    due_at: int
    interval_days: int
    revision: int
    reviewed_at: int


class ReviewProgress(BaseModel):
    total: int
    due: int
    reviewed: int
    reviewed_today: int
    difficult: int


class SubjectProgress(ReviewProgress):
    category: str


class ReviewOverview(ReviewProgress):
    subjects: List[SubjectProgress]
    subject_count: int
    as_of: int


class QuizOption(BaseModel):
    id: str
    text: str


class QuizQuestionItem(BaseModel):
    question: str
    options: List[QuizOption]
    correct_option_id: str
    explanation: str


class QuizResponse(BaseModel):
    document_id: int
    title: str
    quiz: List[QuizQuestionItem]


# --- Stats & Settings ---

class RecentReview(BaseModel):
    id: int
    question: str
    category: str
    last_review_at: int
    last_rating: Literal["again","hard","good","easy"]


class RecentFeedback(BaseModel):
    question_id: int
    question: str
    rating: FeedbackRating
    updated_at: int


class StudyDashboard(BaseModel):
    reviews: Optional[ReviewOverview] = None
    recent_reviews: List[RecentReview]
    feedback_counts: Optional[dict[str,int]] = None
    recent_feedback: List[RecentFeedback]
    recommended_action: Literal["review_due","practice_subject","revisit_feedback","add_document","create_deck","ask_question","continue_studying"]


class DashboardStats(BaseModel):
    total_documents: int
    total_notes: int
    total_chunks: int
    total_questions: int
    categories: List[str]
    recent_documents: List[DocumentOut]
    recent_questions: List[QuestionHistoryItem]
    study_dashboard: Optional[StudyDashboard] = None


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_provider: Provider = "local_simulated"


class DocumentEditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(...,strict=True,ge=0,le=2**63-2)
    title: Optional[str] = Field(None,min_length=1,max_length=255)
    category: Optional[str] = Field(None,min_length=1,max_length=100)
    tags: Optional[str] = Field(None,max_length=500)
    content: Optional[str] = Field(None,min_length=1,max_length=200_000)
