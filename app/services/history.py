"""Validate historical references against the currently owned index."""
import json
from pydantic import ValidationError
from app.schemas import SourceCitation


def current_sources(conn, user_id, raw):
    try:
        items = json.loads(raw or "[]")
    except (ValueError, TypeError):
        return []
    if not isinstance(items, list):
        return []
    result = []
    for item in items:
        try:
            source = SourceCitation.model_validate(item)
        except ValidationError:
            continue
        row = conn.execute("""SELECT c.content,c.page_number,c.chunk_index,d.title
            FROM document_chunks c JOIN documents d ON d.id=c.document_id
            WHERE c.id=? AND c.document_id=? AND d.user_id=?""",
            (source.chunk_id, source.document_id, user_id)).fetchone()
        if row and source.page_number == row["page_number"] and source.chunk_index == row["chunk_index"] and all(
                quote in row["content"] for quote in source.snippet.splitlines() if quote):
            result.append(source.model_copy(update={"document_title":row["title"]}))
    return result
