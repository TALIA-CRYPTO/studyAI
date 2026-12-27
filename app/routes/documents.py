import os
import json
import uuid
from pathlib import Path
from starlette.concurrency import run_in_threadpool
from typing import List, Optional
from fastapi import Depends, APIRouter, UploadFile, File, Form, HTTPException, status, Path as ApiPath
from app.database import get_db, UPLOADS_DIR
from app.security import require_user, rate_limit
from app.schemas import (
    DocumentOut, DocumentDetail, DocumentChunkOut, NoteCreate, DocumentEditRequest,
    SummaryResponse, FlashcardResponse, QuizResponse
)
from app.services.document_processor import DocumentProcessor
from app.services.safe_pdf import parse_pdf
from app.services.embeddings import EmbeddingService
from app.services.ai import AIService
from app.services import document_editing

router = APIRouter(prefix="/documents", tags=["documents"])


def prepare_chunks(pages):
    chunks = DocumentProcessor.chunk_document(pages)
    for chunk in chunks:
        chunk["embedding"] = json.dumps(EmbeddingService.get_local_embedding(chunk["content"]))
    return chunks


async def parse_upload_material(file):
    filename = file.filename or "uploaded_file"
    if len(filename)>255 or not filename or any(ord(ch)<32 for ch in filename) or "/" in filename or chr(92) in filename or filename in (".",".."):
        raise HTTPException(400,"Invalid filename")
    ext = os.path.splitext(filename)[1].lower()

    if ext not in DocumentProcessor.ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Use PDF, TXT or MD."
        )

    file_bytes = await file.read(DocumentProcessor.MAX_FILE_SIZE+1)
    if len(file_bytes) > DocumentProcessor.MAX_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File size exceeds maximum allowed size (25MB)."
        )

    if ext==".pdf" and not file_bytes.startswith(b"%PDF-"):
        raise HTTPException(400,"Invalid PDF signature")
    if ext!=".pdf" and b"\x00" in file_bytes:
        raise HTTPException(400,"Invalid text document")

    # Extract text based on file type
    try:
        if ext == ".pdf":
            pages_content = await run_in_threadpool(parse_pdf,file_bytes)
            file_type = "pdf"
        else:
            text_str = file_bytes.decode("utf-8", errors="strict")
            pages_content = DocumentProcessor.extract_from_text(text_str)
            file_type = "txt" if ext == ".txt" else "md"
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unable to read document. Check its format and limits.")

    # Combine text for stats and duplicate detection
    full_text = "\n\n".join([p["text"] for p in pages_content])
    if len(full_text)>DocumentProcessor.MAX_EXTRACTED_CHARS:
        raise HTTPException(413,"Extracted document exceeds limit")
    return filename,ext,file_bytes,file_type,pages_content,full_text


@router.post("/upload", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    title: Optional[str] = Form(None,max_length=255),
    category: Optional[str] = Form("General",max_length=100),
    tags: Optional[str] = Form("",max_length=500),
    user_id: int = Depends(require_user)
):
    """Uploads and processes a document (PDF, TXT, MD)."""
    filename,ext,file_bytes,file_type,pages_content,full_text=await parse_upload_material(file)
    doc_title = title.strip() if title and title.strip() else os.path.splitext(filename)[0]
    content_hash = DocumentProcessor.compute_hash(full_text)
    char_count = len(full_text)
    word_count = len(full_text.split())

    # Chunking
    chunks_data = await run_in_threadpool(prepare_chunks, pages_content)
    if not chunks_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not generate any text chunks from document."
        )

    # Save original file to disk
    safe_filename = f"{user_id}_{uuid.uuid4().hex}{ext}"
    saved_path = os.path.join(UPLOADS_DIR, safe_filename)
    try:
        with open(saved_path, "xb") as f:
            f.write(file_bytes)
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to store file")

    try:
        # Store in database
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")

            # Individual uploads have independent generated paths.
            # Check for duplicate
            cursor.execute("SELECT id, title FROM documents WHERE content_hash = ? AND user_id = ?", (content_hash,user_id))
            existing = cursor.fetchone()
            if existing:
                raise HTTPException(409,"Document already exists in your library")

            cursor.execute(
                """
                INSERT INTO documents (user_id, title, filename, file_type, category, tags, file_path, char_count, word_count, content_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, doc_title, filename, file_type, category or "General", tags or "", saved_path, char_count, word_count, content_hash)
            )
            doc_id = cursor.lastrowid

            # Insert chunks with embeddings
            for chunk in chunks_data:
                cursor.execute(
                    """
                    INSERT INTO document_chunks (document_id, chunk_index, page_number, content, char_count, embedding)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (doc_id, chunk["chunk_index"], chunk["page_number"], chunk["content"], chunk["char_count"], chunk["embedding"])
                )

            cursor.execute("SELECT * FROM documents WHERE id = ? AND user_id = ?", (doc_id,user_id))
            doc_row = cursor.fetchone()

            return DocumentOut(
                id=doc_row["id"],
                title=doc_row["title"],
                filename=doc_row["filename"],
                file_type=doc_row["file_type"],
                category=doc_row["category"],
                tags=doc_row["tags"],
                char_count=doc_row["char_count"],
                word_count=doc_row["word_count"],
                chunk_count=len(chunks_data),
                created_at=str(doc_row["created_at"])
            )
    except Exception:
        try:
            os.unlink(saved_path)
        except OSError:
            pass
        raise


@router.post("/notes", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def create_note(note: NoteCreate, user_id: int = Depends(require_user)):
    """Creates and processes a manually entered study note."""
    cleaned_content = DocumentProcessor.clean_text(note.content)
    if not cleaned_content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Note content cannot be empty.")

    pages_content = [{"page_number": 1, "text": cleaned_content}]
    content_hash = DocumentProcessor.compute_hash(cleaned_content)
    char_count = len(cleaned_content)
    word_count = len(cleaned_content.split())

    chunks_data = await run_in_threadpool(prepare_chunks, pages_content)

    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        if cursor.execute("SELECT 1 FROM documents WHERE content_hash=? AND user_id=?", (content_hash,user_id)).fetchone():
            raise HTTPException(409,"Document already exists in your library")
        cursor.execute(
            """
            INSERT INTO documents (user_id, title, filename, file_type, category, tags, file_path, char_count, word_count, content_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, note.title.strip(), "manual_note.txt", "note", note.category or "General", note.tags or "", "", char_count, word_count, content_hash)
        )
        doc_id = cursor.lastrowid

        for chunk in chunks_data:
            cursor.execute(
                """
                INSERT INTO document_chunks (document_id, chunk_index, page_number, content, char_count, embedding)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (doc_id, chunk["chunk_index"], chunk["page_number"], chunk["content"], chunk["char_count"], chunk["embedding"])
            )

        cursor.execute("SELECT * FROM documents WHERE id = ? AND user_id = ?", (doc_id,user_id))
        doc_row = cursor.fetchone()

        return DocumentOut(
            id=doc_row["id"],
            title=doc_row["title"],
            filename=doc_row["filename"],
            file_type=doc_row["file_type"],
            category=doc_row["category"],
            tags=doc_row["tags"],
            char_count=doc_row["char_count"],
            word_count=doc_row["word_count"],
            chunk_count=len(chunks_data),
            created_at=str(doc_row["created_at"])
        )


@router.get("", response_model=List[DocumentOut])
async def list_documents(category: Optional[str] = None, user_id: int = Depends(require_user)):
    """Lists all stored documents with their chunk counts."""
    with get_db() as conn:
        cursor = conn.cursor()
        sql = """
            SELECT d.*, COUNT(c.id) AS chunk_count
            FROM documents d
            LEFT JOIN document_chunks c ON d.id = c.document_id
            WHERE d.user_id = ?
        """
        params = [user_id]
        if category and category != "All":
            sql += " AND d.category = ?"
            params.append(category)

        sql += " GROUP BY d.id ORDER BY d.id DESC"
        cursor.execute(sql, params)
        rows = cursor.fetchall()

        results = []
        for r in rows:
            results.append(DocumentOut(
                id=r["id"],
                title=r["title"],
                filename=r["filename"],
                file_type=r["file_type"],
                category=r["category"],
                tags=r["tags"],
                char_count=r["char_count"],
                word_count=r["word_count"],
                chunk_count=r["chunk_count"],
                created_at=str(r["created_at"])
            ))
        return results


@router.get("/{document_id}", response_model=DocumentDetail)
async def get_document(document_id: int, user_id: int = Depends(require_user)):
    """Retrieves document details and all associated chunks."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM documents WHERE id = ? AND user_id = ?", (document_id,user_id))
        doc_row = cursor.fetchone()
        if not doc_row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

        cursor.execute(
            "SELECT id, document_id, chunk_index, page_number, content, char_count, created_at FROM document_chunks WHERE document_id = ? AND EXISTS (SELECT 1 FROM documents d WHERE d.id=document_chunks.document_id AND d.user_id=?) ORDER BY chunk_index ASC",
            (document_id,user_id)
        )
        chunk_rows = cursor.fetchall()

        chunks = [
            DocumentChunkOut(
                id=cr["id"],
                document_id=cr["document_id"],
                chunk_index=cr["chunk_index"],
                page_number=cr["page_number"],
                content=cr["content"],
                char_count=cr["char_count"],
                created_at=str(cr["created_at"])
            )
            for cr in chunk_rows
        ]

        return DocumentDetail(
            id=doc_row["id"],
            title=doc_row["title"],
            filename=doc_row["filename"],
            file_type=doc_row["file_type"],
            category=doc_row["category"],
            tags=doc_row["tags"],
            char_count=doc_row["char_count"],
            word_count=doc_row["word_count"],
            chunk_count=len(chunks),
            created_at=str(doc_row["created_at"]),
            editing_enabled=document_editing.enabled(),
            chunks=chunks
        )


@router.delete("/{document_id}", status_code=status.HTTP_200_OK)
async def delete_document(document_id: int, user_id: int = Depends(require_user)):
    """Deletes a document, its chunks, and its saved file."""
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row=conn.execute("SELECT file_path FROM documents WHERE id=? AND user_id=?",(document_id,user_id)).fetchone()
        if not row:
            raise HTTPException(404,"Document not found.")
        file_path=row["file_path"]
        conn.execute("DELETE FROM documents WHERE id=? AND user_id=?",(document_id,user_id))
        shared=bool(file_path and conn.execute("SELECT 1 FROM documents WHERE file_path=?",(file_path,)).fetchone())
    # Commit index removal first; never lose the original on transaction failure.
    result={"message":"Document deleted successfully","document_id":document_id}
    if file_path and not shared and Path(file_path).resolve().parent == Path(UPLOADS_DIR).resolve() and not os.path.islink(file_path):
        try:
            os.unlink(file_path)
        except FileNotFoundError:
            pass
        except OSError:
            result["message"]="Document removed from index; stored file cleanup requires administrator attention."
    return result


@router.post("/{document_id}/summarize", response_model=SummaryResponse)
async def summarize_document(document_id: int, user_id: int = Depends(require_user)):
    """Generates an executive summary and key points for a document."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT title FROM documents WHERE id = ? AND user_id = ?", (document_id,user_id))
        doc = cursor.fetchone()
        if not doc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

        cursor.execute(
            "SELECT content, page_number, chunk_index FROM document_chunks WHERE document_id = ? AND EXISTS (SELECT 1 FROM documents d WHERE d.id=document_chunks.document_id AND d.user_id=?) ORDER BY chunk_index ASC",
            (document_id,user_id)
        )
        chunks = cursor.fetchall()
        chunks_data = [dict(c) for c in chunks]

        summary_data = AIService.generate_summary(doc["title"], chunks_data)
        return SummaryResponse(
            document_id=document_id,
            title=doc["title"],
            summary=summary_data["summary"],
            key_points=summary_data["key_points"]
        )


@router.post("/{document_id}/flashcards", response_model=FlashcardResponse)
async def flashcards_document(document_id: int, user_id: int = Depends(require_user)):
    """Generates study flashcards from a document."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT title FROM documents WHERE id = ? AND user_id = ?", (document_id,user_id))
        doc = cursor.fetchone()
        if not doc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

        cursor.execute(
            "SELECT content, page_number, chunk_index FROM document_chunks WHERE document_id = ? AND EXISTS (SELECT 1 FROM documents d WHERE d.id=document_chunks.document_id AND d.user_id=?) ORDER BY chunk_index ASC",
            (document_id,user_id)
        )
        chunks = cursor.fetchall()
        chunks_data = [dict(c) for c in chunks]

        cards = AIService.generate_flashcards(doc["title"], chunks_data)
        return FlashcardResponse(
            document_id=document_id,
            title=doc["title"],
            flashcards=cards
        )


@router.post("/{document_id}/quiz", response_model=QuizResponse)
async def quiz_document(document_id: int, user_id: int = Depends(require_user)):
    """Generates practice quiz questions from a document."""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT title FROM documents WHERE id = ? AND user_id = ?", (document_id,user_id))
        doc = cursor.fetchone()
        if not doc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

        cursor.execute(
            "SELECT content, page_number, chunk_index FROM document_chunks WHERE document_id = ? AND EXISTS (SELECT 1 FROM documents d WHERE d.id=document_chunks.document_id AND d.user_id=?) ORDER BY chunk_index ASC",
            (document_id,user_id)
        )
        chunks = cursor.fetchall()
        chunks_data = [dict(c) for c in chunks]

        quiz = AIService.generate_quiz(doc["title"], chunks_data)
        return QuizResponse(
            document_id=document_id,
            title=doc["title"],
            quiz=quiz
        )


# Phase 4D: explicit edit resource; independent of upload/parsing paths.
@router.get("/{document_id}/edit")
def read_edit(document_id: int = ApiPath(...,ge=1,le=2**63-1),user_id: int = Depends(require_user)):
    if not document_editing.enabled():raise HTTPException(404,"Document editing unavailable")
    with get_db() as conn:
        conn.execute("BEGIN")
        return document_editing.view(conn,user_id,document_id)


@router.patch("/{document_id}/edit")
def patch_edit(payload: DocumentEditRequest,document_id: int = ApiPath(...,ge=1,le=2**63-1),user_id: int = Depends(require_user)):
    if not document_editing.enabled():raise HTTPException(404,"Document editing unavailable")
    rate_limit(f"document_edit:{user_id}",10)
    return document_editing.edit(user_id,document_id,payload)


@router.post("/{document_id}/replace")
async def replace_upload(file: UploadFile=File(...),revision: int=Form(...,ge=0,le=2**63-2),
                         document_id: int=ApiPath(...,ge=1,le=2**63-1),user_id: int=Depends(require_user)):
    if not document_editing.enabled():raise HTTPException(404,"Document editing unavailable")
    rate_limit(f"document_edit:{user_id}",10)
    # Reject foreign and stale requests before invoking the upload parser.
    with get_db() as conn:
        doc=document_editing.owned(conn,user_id,document_id)
        if doc["revision"]!=revision or doc["file_type"]=="note":
            raise HTTPException(409,"Document unavailable for file replacement")
    filename,ext,file_bytes,file_type,pages,text=await parse_upload_material(file)
    return await run_in_threadpool(document_editing.replace_upload,user_id,document_id,revision,
                                  filename,ext,file_bytes,file_type,pages,text,UPLOADS_DIR)
