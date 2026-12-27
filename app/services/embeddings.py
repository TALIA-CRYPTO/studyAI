import re
import math
import json
from typing import List, Dict, Optional
import httpx


class EmbeddingService:
    """Provides vector embeddings and similarity computations.
    Includes a local subword/n-gram hashing vectorizer (always available offline)
    and optional external API embedding providers (Gemini, OpenAI).
    """

    VECTOR_DIM = 128

    @staticmethod
    def _tokenize(text: str) -> List[str]:
        """Extracts lowercase alphanumeric words and n-grams."""
        words = re.findall(r"\b[a-zA-Z0-9_]{2,}\b", text.lower())
        tokens = list(words)
        # Add character tri-grams for subword matching (e.g., "polymorph" in "polymorphism")
        for word in words:
            if len(word) >= 4:
                for i in range(len(word) - 2):
                    tokens.append(f"#{word[i:i+3]}")
        return tokens

    @classmethod
    def get_local_embedding(cls, text: str) -> List[float]:
        """Generates a dense unit-normalized vector using hashing vectorization with subwords."""
        tokens = cls._tokenize(text)
        if not tokens:
            return [0.0] * cls.VECTOR_DIM

        vector = [0.0] * cls.VECTOR_DIM
        for token in tokens:
            # Deterministic hash to bucket
            h = 0
            for char in token:
                h = (h * 31 + ord(char)) & 0xFFFFFFFF
            idx = h % cls.VECTOR_DIM
            # Deterministic sign
            sign = 1.0 if ((h >> 8) & 1) == 0 else -1.0
            vector[idx] += sign

        # Unit normalize (L2 norm)
        norm = math.sqrt(sum(x * x for x in vector))
        if norm > 1e-9:
            vector = [x / norm for x in vector]

        return vector

    @classmethod
    async def get_gemini_embedding(cls, text: str, api_key: str) -> Optional[List[float]]:
        """Calls Google Gemini Embedding API."""
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/text-embedding-004:embedContent"
            payload = {
                "model": "models/text-embedding-004",
                "content": {"parts": [{"text": text[:2000]}]}
            }
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.post(url, json=payload,headers={"x-goog-api-key":api_key})
                if res.status_code == 200:
                    data = res.json()
                    values = data.get("embedding", {}).get("values", [])
                    if values:
                        return values
        except Exception:
            pass
        return None

    @classmethod
    async def get_openai_embedding(cls, text: str, api_key: str) -> Optional[List[float]]:
        """Calls OpenAI Embedding API."""
        try:
            url = "https://api.openai.com/v1/embeddings"
            headers = {"Authorization": f"Bearer {api_key}"}
            payload = {
                "model": "text-embedding-3-small",
                "input": text[:2000]
            }
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.post(url, headers=headers, json=payload)
                if res.status_code == 200:
                    data = res.json()
                    return data["data"][0]["embedding"]
        except Exception:
            pass
        return None

    @classmethod
    async def generate_embedding(
        cls,
        text: str,
        provider: str = "local",
        api_key: Optional[str] = None
    ) -> List[float]:
        """Generates embedding using requested provider with automatic fallback to local vectorizer."""
        if provider == "gemini" and api_key:
            emb = await cls.get_gemini_embedding(text, api_key)
            if emb:
                return emb
        elif provider == "openai" and api_key:
            emb = await cls.get_openai_embedding(text, api_key)
            if emb:
                return emb

        # Default fallback
        return cls.get_local_embedding(text)

    @staticmethod
    def cosine_similarity(v1: List[float], v2: List[float]) -> float:
        """Computes cosine similarity between two vectors."""
        # Invalid or non-finite stored vectors must never receive a relevance boost.
        if not isinstance(v1,list) or not isinstance(v2,list) or not v1 or len(v1) != len(v2):
            return 0.0
        if any(type(x) not in (int,float) or not math.isfinite(x) for vector in (v1,v2) for x in vector):
            return 0.0
        dot = sum(a*b for a,b in zip(v1,v2))
        norm1 = math.hypot(*v1)
        norm2 = math.hypot(*v2)
        if norm1 <= 1e-9 or norm2 <= 1e-9:
            return 0.0
        score = dot / norm1 / norm2
        return max(0.0,min(1.0,score)) if math.isfinite(score) else 0.0

    @classmethod
    def decode_local_embedding(cls, encoded: str):
        """Accept only the existing, known local vector format (no auto-reindex)."""
        try:
            vector = json.loads(encoded)
            if (isinstance(vector,list) and len(vector)==cls.VECTOR_DIM and
                all(type(x) in (int,float) and math.isfinite(x) and abs(x)<=1.000001 for x in vector)):
                norm=math.hypot(*vector)
                if norm<=1e-9 or abs(norm-1.0)<=1e-5:
                    return vector
        except (ValueError, TypeError, OverflowError):
            pass
        return None
