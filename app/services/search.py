import re
import json
import sqlite3
from typing import List, Dict, Any, Optional
from app.services.embeddings import EmbeddingService


class SearchService:
    """Provides keyword, semantic, and hybrid search across documents and chunks."""

    @staticmethod
    def _calculate_lexical_score(query: str, text: str, title: str = "", tags: str = "") -> float:
        """Calculates lexical relevance score based on token frequency and term coverage."""
        query_words = [w.lower() for w in re.findall(r"\b\w+\b", query) if len(w) > 1]
        if not query_words:
            return 0.0

        text_lower = text.lower()
        title_lower = title.lower()
        tags_lower = tags.lower()

        matched_terms = 0
        total_freq = 0

        for word in query_words:
            count = text_lower.count(word)
            if count > 0:
                matched_terms += 1
                total_freq += min(count, 5)  # cap frequency to prevent distortion

            # Boost for title or tag match
            if word in title_lower:
                total_freq += 3
            if word in tags_lower:
                total_freq += 2

        # Term coverage (what % of query words appeared)
        coverage = matched_terms / len(query_words)
        freq_factor = min(1.0, total_freq / (len(query_words) * 3))

        score = (coverage * 0.7) + (freq_factor * 0.3)
        return round(min(1.0, score), 4)

    @staticmethod
    def _create_snippet(text: str, query: str, max_length: int = 250) -> str:
        """Extracts the most relevant snippet around query terms."""
        query_words = [w.lower() for w in re.findall(r"\b\w+\b", query) if len(w) > 2]
        if not query_words:
            return text[:max_length] + ("..." if len(text) > max_length else "")

        # Find first matching word position
        pos = -1
        text_lower = text.lower()
        for word in query_words:
            idx = text_lower.find(word)
            if idx != -1:
                pos = idx
                break

        if pos == -1:
            return text[:max_length] + ("..." if len(text) > max_length else "")

        # Center window around match
        start = max(0, pos - 60)
        end = min(len(text), start + max_length)

        snippet = text[start:end].strip()
        if start > 0:
            snippet = "..." + snippet
        if end < len(text):
            snippet = snippet + "..."

        return snippet

    @classmethod
    async def search_chunks(
        cls,
        conn: sqlite3.Connection,
        query: str,
        user_id: int,
        document_id: Optional[int] = None,
        category: Optional[str] = None,
        top_k: int = 5,
        mode: str = "hybrid"  # "hybrid", "semantic", "lexical"
    ) -> List[Dict[str, Any]]:
        """Searches document chunks and ranks by score."""
        sql = """
            SELECT 
                c.id AS chunk_id,
                c.document_id,
                c.chunk_index,
                c.page_number,
                c.content,
                c.embedding,
                d.title AS document_title,
                d.category,
                d.tags
            FROM document_chunks c
            JOIN documents d ON c.document_id = d.id
            WHERE d.user_id = ?
        """
        params = [user_id]

        if document_id:
            sql += " AND c.document_id = ?"
            params.append(document_id)

        if category and category != "All":
            sql += " AND d.category = ?"
            params.append(category)

        cursor = conn.execute(sql, params)
        rows = cursor.fetchall()

        if not rows:
            return []

        # Generate query embedding for semantic comparison
        query_vector = EmbeddingService.get_local_embedding(query)

        scored_results = []
        for row in rows:
            chunk_text = row["content"]
            title = row["document_title"]
            tags = row["tags"]

            # Lexical score
            lexical_score = cls._calculate_lexical_score(query, chunk_text, title, tags)

            # Semantic score
            semantic_score = 0.0
            if row["embedding"]:
                try:
                    chunk_vector = json.loads(row["embedding"])
                    semantic_score = EmbeddingService.cosine_similarity(query_vector, chunk_vector)
                except Exception:
                    semantic_score = 0.0

            # Mode selection
            if mode == "lexical":
                combined_score = lexical_score
            elif mode == "semantic":
                combined_score = semantic_score
            else:  # hybrid
                # Balanced hybrid score with slight bonus for high lexical matches
                combined_score = (0.55 * semantic_score) + (0.45 * lexical_score)
                # Boost if exact phrase in title
                if query.lower() in title.lower():
                    combined_score = min(1.0, combined_score + 0.15)

            if combined_score > 0.05 or lexical_score > 0.1:
                snippet = cls._create_snippet(chunk_text, query)
                scored_results.append({
                    "chunk_id": row["chunk_id"],
                    "document_id": row["document_id"],
                    "document_title": title,
                    "category": row["category"],
                    "tags": tags,
                    "page_number": row["page_number"],
                    "chunk_index": row["chunk_index"],
                    "content": chunk_text,
                    "snippet": snippet,
                    "score": round(combined_score, 4),
                    "lexical_score": round(lexical_score, 4),
                    "semantic_score": round(semantic_score, 4)
                })

        # Sort descending by score
        scored_results.sort(key=lambda x: x["score"], reverse=True)
        return scored_results[:top_k]
