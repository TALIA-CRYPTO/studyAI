import re
import json
import sqlite3
import os
import heapq
from collections import Counter
from app.services.text_relevance import academic_question, question_terms, terms
from typing import List, Dict, Any, Optional
from app.services.embeddings import EmbeddingService
from app.services.semantic import semantic_enabled, concepts, query_concepts, coverage, multi_enabled, clause_queries, enough


class BoundedCandidates:
    """Retain the exact global top-k and one champion per facet."""
    def __init__(self, limit, facets):
        self.limit=limit
        self.heap=[]
        self.facets=[None]*facets if facets>1 else []

    def add(self,item):
        key=(item["score"],-item["chunk_id"])
        entry=(*key,item)
        if len(self.heap)<self.limit:
            heapq.heappush(self.heap,entry)
        elif key>self.heap[0][:2]:
            heapq.heapreplace(self.heap,entry)
        for i,current in enumerate(self.facets):
            score=item["_clause_scores"][i]
            if score>=.55 and (current is None or (score,*key)>(current["_clause_scores"][i],current["score"],-current["chunk_id"])):
                self.facets[i]=item

    def select(self):
        result=[]; seen=set()
        for item in self.facets+[x[2] for x in sorted(self.heap,key=lambda x:x[:2],reverse=True)]:
            if len(result)>=self.limit:break
            if item is not None and item["chunk_id"] not in seen:
                result.append(item); seen.add(item["chunk_id"])
        return result


class SearchService:
    """Provides keyword, semantic, and hybrid search across documents and chunks."""

    @staticmethod
    def _calculate_lexical_score(query: str, text: str, title: str = "", tags: str = "") -> float:
        """Match whole normalized content terms rather than substrings or stopwords."""
        query_words = question_terms(query)
        if not query_words:
            return 0.0
        counts = Counter(terms(text))
        title_terms,tag_terms=set(terms(title)),set(terms(tags))
        matched=sum(w in counts for w in query_words)
        coverage=matched/len(query_words)
        metadata=sum(w in title_terms or w in tag_terms for w in query_words)/len(query_words)
        frequency=sum(min(3,counts[w]) for w in query_words)/(3*len(query_words))
        return round(min(1.0,.78*coverage+.12*frequency+.10*metadata),4)

    @staticmethod
    def _create_snippet(text: str, query: str, max_length: int = 250) -> str:
        """Extracts the most relevant snippet around query terms."""
        query_words = question_terms(query)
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
        optimized=mode=="hybrid" and semantic_enabled() and os.getenv("STUDYAI_BOUNDED_RETRIEVAL")=="1"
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

        if not academic_question(query) or not question_terms(query):
            return []
        if optimized:
            # Concept hybrid does not use stored hash embeddings.
            sql=sql.replace("c.embedding,", "")
        cursor = conn.execute(sql, params)
        rows = cursor if optimized else cursor.fetchall()

        if not rows:
            return []

        # Phase 4B: bounded concept retrieval on the existing owner-filtered rows.
        # No new embeddings or migration. The pure legacy semantic mode is unchanged.
        if mode=="hybrid" and semantic_enabled():
            query_words=query_concepts(query)
            if query_words:
                groups=clause_queries(query) if multi_enabled() else [query_words]
                ranked=[]
                bounded=BoundedCandidates(top_k,len(groups)) if optimized else None
                lexical_words=question_terms(query) if optimized else None
                metadata_cache={}
                for row in rows:
                    content=row["content"]
                    words=concepts(content)
                    clause_scores=[coverage(group,words) for group in groups]
                    concept_score=max(clause_scores)
                    if not concept_score:
                        continue
                    if optimized:
                        # Reuse only within this owner-filtered request, bounded to 256 documents.
                        key=row["document_id"]
                        if key not in metadata_cache:
                            value=set(terms(row["document_title"]))|set(terms(row["tags"] or ""))
                            if len(metadata_cache)<256:metadata_cache[key]=value
                        else:value=metadata_cache[key]
                        counts=Counter(terms(content))
                        n=len(lexical_words)
                        lexical_coverage=sum(w in counts for w in lexical_words)/n
                        frequency=sum(min(3,counts[w]) for w in lexical_words)/(3*n)
                        metadata=sum(w in value for w in lexical_words)/n
                        lexical_score=round(min(1.0,.78*lexical_coverage+.12*frequency+.10*metadata),4)
                    else:
                        lexical_score=cls._calculate_lexical_score(query,content,row["document_title"],row["tags"] or "")
                    score=round(.83*concept_score+.17*lexical_score,4)
                    item={"chunk_id":row["chunk_id"],"document_id":row["document_id"],
                                   "chunk_index":row["chunk_index"],"page_number":row["page_number"],
                                   "document_title":row["document_title"],"category":row["category"],"tags":row["tags"],
                                   "content":content,"score":score,"lexical_score":lexical_score,
                                   "semantic_score":round(concept_score,4),"_clause_scores":clause_scores}
                    if bounded is not None:bounded.add(item)
                    else:ranked.append(item)
                if bounded is not None:
                    selected=bounded.select()
                    for item in selected:
                        item.pop("_clause_scores",None)
                        item["snippet"]=cls._create_snippet(item["content"],query)
                    return selected
                ranked.sort(key=lambda x:(-x["score"],x["chunk_id"]))
                selected=[];seen=set()
                if len(groups)>1:
                    # Reserve a candidate for each facet before filling remaining slots.
                    for i,group in enumerate(groups):
                        eligible=[r for r in ranked if r["_clause_scores"][i]>=.55]
                        if not eligible:continue
                        best=max(eligible,key=lambda r:(r["_clause_scores"][i],r["score"],-r["chunk_id"]))
                        if best["chunk_id"] not in seen and len(selected)<top_k:
                            selected.append(best);seen.add(best["chunk_id"])
                for item in ranked:
                    if len(selected)>=top_k:break
                    if item["chunk_id"] not in seen:
                        selected.append(item);seen.add(item["chunk_id"])
                for item in selected:
                    item.pop("_clause_scores",None)
                    item["snippet"]=cls._create_snippet(item["content"],query)
                return selected
            return []

        # Generate query embedding for semantic comparison
        query_vector = EmbeddingService.get_local_embedding(" ".join(question_terms(query)))

        scored_results = []
        for row in rows:
            chunk_text = row["content"]
            title = row["document_title"]
            tags = row["tags"]

            # Lexical score
            lexical_score = cls._calculate_lexical_score(query, chunk_text, title, tags)

            # Semantic score
            semantic_score = 0.0
            if mode != "lexical" and row["embedding"]:
                try:
                    chunk_vector = EmbeddingService.decode_local_embedding(row["embedding"])
                    if chunk_vector is not None:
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
                combined_score = (0.30 * semantic_score) + (0.70 * lexical_score)
                # Boost if exact phrase in title
                if academic_question(query).lower() in title.lower():
                    combined_score = min(1.0, combined_score + 0.15)

            admitted = (
                lexical_score > 0 if mode == "lexical" else
                semantic_score > .05 if mode == "semantic" else
                lexical_score > 0 or semantic_score > .15
            )
            if admitted:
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
        scored_results.sort(key=lambda x: (-x["score"],x["chunk_id"]))
        return scored_results[:top_k]
