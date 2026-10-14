from typing import List, Optional, Any
from pydantic import BaseModel, Field


# --- Document Schemas ---

class NoteCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    content: str = Field(..., min_length=1)
    category: Optional[str] = "General"
    tags: Optional[str] = ""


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

class QuestionRequest(BaseModel):
    question: str = Field(..., min_length=2)
    document_id: Optional[int] = None
    category: Optional[str] = None
    top_k: Optional[int] = 4
    provider: Optional[str] = "auto"  # "auto", "gemini", "openai", "local_simulated"
    api_key: Optional[str] = None


class SourceCitation(BaseModel):
    document_id: int
    document_title: str
    chunk_id: int
    chunk_index: int
    page_number: int
    score: float
    snippet: str


class QuestionResponse(BaseModel):
    id: Optional[int] = None
    question: str
    answer: str
    sources: List[SourceCitation]
    confidence: float
    model_used: str
    created_at: Optional[str] = None


class QuestionHistoryItem(BaseModel):
    id: int
    question: str
    answer: str
    sources: List[SourceCitation]
    model_used: str
    created_at: str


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

class DashboardStats(BaseModel):
    total_documents: int
    total_notes: int
    total_chunks: int
    total_questions: int
    categories: List[str]
    recent_documents: List[DocumentOut]
    recent_questions: List[QuestionHistoryItem]


class SettingsUpdate(BaseModel):
    gemini_api_key: Optional[str] = None
    openai_api_key: Optional[str] = None
    default_provider: Optional[str] = "auto"
    chunk_size: Optional[int] = 500
    chunk_overlap: Optional[int] = 100
