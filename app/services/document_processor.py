import re
import hashlib
import unicodedata
from typing import List, Dict, Any, Tuple
from pypdf import PdfReader
import io


class DocumentProcessor:
    """Handles file validation, text extraction, cleaning, duplicate detection, and chunking."""

    ALLOWED_EXTENSIONS = {".txt", ".pdf", ".md"}
    MAX_FILE_SIZE = 25 * 1024 * 1024  # 25 MB
    MAX_EXTRACTED_CHARS = 1_000_000
    MAX_PDF_PAGES = 300

    @staticmethod
    def compute_hash(text: str) -> str:
        """Computes SHA-256 hash of normalized text for duplicate detection."""
        normalized = re.sub(r"\s+", " ", text.strip().lower())
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    @staticmethod
    def clean_text(text: str) -> str:
        """Cleans extracted text while preserving meaningful structure.

        - Normalizes Unicode (NFKC)
        - Removes control characters except newline and tab
        - Normalizes Windows line breaks to Unix
        - Removes repeated excessive blank lines
        - Strips whitespace from each line
        """
        if not text:
            return ""

        # Normalize unicode
        text = unicodedata.normalize("NFKC", text)

        # Replace Windows / Mac line endings
        text = text.replace("\r\n", "\n").replace("\r", "\n")

        # Remove null bytes and non-printable control chars (keep \n, \t)
        text = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", text)

        # Strip trailing/leading spaces on lines
        lines = [line.strip() for line in text.split("\n")]

        # Collapse 3+ empty lines into 2
        cleaned_lines = []
        consecutive_empty = 0
        for line in lines:
            if not line:
                consecutive_empty += 1
                if consecutive_empty <= 2:
                    cleaned_lines.append(line)
            else:
                consecutive_empty = 0
                cleaned_lines.append(line)

        cleaned_text = "\n".join(cleaned_lines).strip()
        return cleaned_text

    @classmethod
    def extract_from_pdf(cls, file_bytes: bytes) -> List[Dict[str, Any]]:
        """Extracts text per page from PDF bytes. Returns list of {page_number, text}."""
        pages_content = []
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            if reader.is_encrypted or len(reader.pages)>cls.MAX_PDF_PAGES:
                raise ValueError("Encrypted or oversized PDF")
            total=0
            for idx, page in enumerate(reader.pages):
                page_text = page.extract_text() or ""
                cleaned = cls.clean_text(page_text)
                total+=len(cleaned)
                if total>cls.MAX_EXTRACTED_CHARS:
                    raise ValueError("Extracted PDF too large")
                if cleaned:
                    pages_content.append({
                        "page_number": idx + 1,
                        "text": cleaned
                    })
        except Exception as e:
            raise ValueError(f"Failed to extract text from PDF: {str(e)}")

        if not pages_content:
            raise ValueError("The PDF document contains no readable text.")

        return pages_content

    @classmethod
    def extract_from_text(cls, text_content: str) -> List[Dict[str, Any]]:
        """Extracts text for TXT/MD/Note."""
        cleaned = cls.clean_text(text_content)
        if not cleaned:
            raise ValueError("Document content is empty after cleaning.")
        return [{"page_number": 1, "text": cleaned}]

    @classmethod
    def chunk_document(
        cls,
        pages_content: List[Dict[str, Any]],
        chunk_size: int = 500,
        chunk_overlap: int = 100
    ) -> List[Dict[str, Any]]:
        """Splits document text into semantic chunks respecting paragraphs and sentences.
        Tracks page_number and chunk_index.
        """
        chunks = []
        chunk_index = 0

        for page_info in pages_content:
            page_num = page_info["page_number"]
            page_text = page_info["text"]

            # Split into natural paragraphs first
            paragraphs = [p.strip() for p in page_text.split("\n\n") if p.strip()]

            current_chunk = ""
            for para in paragraphs:
                # If paragraph fits comfortably in current chunk
                if len(current_chunk) + len(para) + 2 <= chunk_size:
                    if current_chunk:
                        current_chunk += "\n\n" + para
                    else:
                        current_chunk = para
                else:
                    # Current chunk is full, commit it
                    if current_chunk:
                        chunks.append({
                            "chunk_index": chunk_index,
                            "page_number": page_num,
                            "content": current_chunk,
                            "char_count": len(current_chunk)
                        })
                        chunk_index += 1

                        # Carry over overlap if possible
                        if len(current_chunk) > chunk_overlap:
                            overlap_text = current_chunk[-chunk_overlap:].strip()
                            # Try to cut at word boundary
                            if " " in overlap_text:
                                overlap_text = overlap_text.split(" ", 1)[-1]
                            current_chunk = overlap_text + "\n" + para
                        else:
                            current_chunk = para
                    else:
                        # Paragraph itself is longer than chunk_size, split by sentences or words
                        sentences = re.split(r"(?<=[.!?]) +", para)
                        sub_chunk = ""
                        for sent in sentences:
                            if len(sub_chunk) + len(sent) + 1 <= chunk_size:
                                sub_chunk = (sub_chunk + " " + sent).strip()
                            else:
                                if sub_chunk:
                                    chunks.append({
                                        "chunk_index": chunk_index,
                                        "page_number": page_num,
                                        "content": sub_chunk,
                                        "char_count": len(sub_chunk)
                                    })
                                    chunk_index += 1
                                sub_chunk = sent
                        current_chunk = sub_chunk

            if current_chunk:
                chunks.append({
                    "chunk_index": chunk_index,
                    "page_number": page_num,
                    "content": current_chunk,
                    "char_count": len(current_chunk)
                })
                chunk_index += 1

        return chunks
