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

        - Normalizes Unicode (NFC), preserving compatibility characters
        - Removes control characters except newline and tab
        - Normalizes Windows line breaks to Unix
        - Removes repeated excessive blank lines
        - Strips trailing whitespace, retaining indentation
        """
        if not text:
            return ""

        # Normalize unicode
        text = unicodedata.normalize("NFC", text)

        # Replace Windows / Mac line endings
        text = text.replace("\r\n", "\n").replace("\r", "\n")

        # Remove null bytes and non-printable control chars (keep \n, \t)
        text = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", text)

        # Strip trailing/leading spaces on lines
        lines = [line.rstrip() for line in text.split("\n")]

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

        cleaned_text = "\n".join(cleaned_lines).strip("\n")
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
        """Lossless overlapping windows, preferring paragraph/sentence/word boundaries.

        Preserve page numbers and exact text. A hard split handles an arbitrarily
        long word or sentence. Each next window advances by at least one character.
        """
        if not isinstance(chunk_size,int) or not isinstance(chunk_overlap,int) or chunk_size <= 0 or not 0 <= chunk_overlap < chunk_size:
            raise ValueError("Require chunk_size > 0 and 0 <= chunk_overlap < chunk_size")
        chunks = []
        for page in pages_content:
            text = page["text"]
            if not text.strip():
                continue
            start = 0
            while start < len(text):
                end = min(start + chunk_size, len(text))
                if end < len(text):
                    earliest = start + max(chunk_overlap + 1, int(chunk_size * .60))
                    window = text[start:end]
                    # Prefer a natural boundary near the end of the allowed window.
                    for pattern in (r"\n\n+", r"(?<=[.!?])\s+", r"\n", r"\s+"):
                        boundaries = [start+m.end() for m in re.finditer(pattern,window)
                                      if start+m.end() >= earliest]
                        if boundaries:
                            end = boundaries[-1]
                            break
                content = text[start:end]
                chunks.append({"chunk_index":len(chunks),"page_number":page["page_number"],
                               "content":content,"char_count":len(content)})
                if end == len(text):
                    break
                start = end - chunk_overlap
        return chunks
