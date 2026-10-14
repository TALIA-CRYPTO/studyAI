from typing import Optional
from fastapi import APIRouter, Query, HTTPException
from app.database import get_db
from app.schemas import SearchResponse, SearchResultItem
from app.services.search import SearchService

router = APIRouter(prefix="/search", tags=["search"])


@router.get("", response_model=SearchResponse)
async def search_knowledge(
    q: str = Query(..., min_length=1, description="Search query string"),
    category: Optional[str] = Query(None, description="Category filter"),
    document_id: Optional[int] = Query(None, description="Filter to a specific document"),
    mode: str = Query("hybrid", regex="^(hybrid|semantic|lexical)$", description="Search algorithm mode"),
    top_k: int = Query(5, ge=1, le=20, description="Max results to return")
):
    """Searches the knowledge base using lexical, semantic, or hybrid retrieval."""
    clean_query = q.strip()
    if not clean_query:
        return SearchResponse(query="", total_results=0, results=[])

    with get_db() as conn:
        results = await SearchService.search_chunks(
            conn=conn,
            query=clean_query,
            document_id=document_id,
            category=category,
            top_k=top_k,
            mode=mode
        )

        formatted_items = [
            SearchResultItem(
                chunk_id=r["chunk_id"],
                document_id=r["document_id"],
                document_title=r["document_title"],
                category=r["category"],
                tags=r["tags"],
                page_number=r["page_number"],
                chunk_index=r["chunk_index"],
                snippet=r["snippet"],
                score=r["score"],
                lexical_score=r["lexical_score"],
                semantic_score=r["semantic_score"]
            )
            for r in results
        ]

        return SearchResponse(
            query=clean_query,
            total_results=len(formatted_items),
            results=formatted_items
        )
