"""Mocked provider reliability checks; never call paid APIs."""
import json
import httpx
import unittest
from unittest.mock import patch, AsyncMock
from app.services.ai import AIService


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_retry_transient_status_but_not_authentication_failure(self):
        real_client=httpx.AsyncClient
        calls=[]
        def handler(request):
            calls.append(request)
            if len(calls)==1:return httpx.Response(503)
            return httpx.Response(200,json={"choices":[{"message":{"content":"mocked output"}}]})
        with patch("app.services.ai.httpx.AsyncClient",side_effect=lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw)):
            result=await AIService.call_openai("synthetic prompt","synthetic-key")
        self.assertEqual(result,"mocked output")
        self.assertEqual(len(calls),2)
        calls.clear()
        def denied(request):
            calls.append(request);return httpx.Response(401)
        with patch("app.services.ai.httpx.AsyncClient",side_effect=lambda **kw:real_client(transport=httpx.MockTransport(denied),**kw)):
            self.assertIsNone(await AIService.call_openai("synthetic prompt","synthetic-key"))
        self.assertEqual(len(calls),1)

    async def test_read_timeout_is_not_retried(self):
        real_client=httpx.AsyncClient
        calls=[]
        def handler(request):
            calls.append(request);raise httpx.ReadTimeout("synthetic",request=request)
        with patch("app.services.ai.httpx.AsyncClient",side_effect=lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw)):
            self.assertIsNone(await AIService.call_gemini("synthetic prompt","synthetic-key"))
        self.assertEqual(len(calls),1)
        self.assertNotIn("synthetic-key",str(calls[0].url))

    async def test_invalid_cloud_claim_or_citation_falls_back_to_evidence(self):
        chunks=[{"chunk_id":1,"document_id":1,"document_title":"Network notes","page_number":3,
                 "chunk_index":0,"score":0.8,"content":"TCP provides reliable ordered byte delivery."}]
        with patch.object(AIService,"call_openai",AsyncMock(return_value=json.dumps({"selected":[{"source_id":999,"quote":"Made up."}]}))):
            result=await AIService.answer_question("What is TCP?",chunks,"openai","synthetic-key")
        self.assertNotIn("Made up",result.answer)
        self.assertIn("TCP provides reliable",result.answer)
        self.assertIn("invalid",result.model)
        self.assertEqual([e.chunk["chunk_id"] for e in result.evidence],[1])
        with patch.object(AIService,"call_openai",AsyncMock(return_value=json.dumps({"selected":[{"source_id":1,"quote":chunks[0]["content"]}]}))):
            result=await AIService.answer_question("What is TCP?",chunks,"openai","synthetic-key")
        self.assertEqual(result.model,"OpenAI evidence selector")
        self.assertEqual([e.chunk["chunk_id"] for e in result.evidence],[1])

    async def test_insufficient_evidence_never_calls_provider(self):
        with patch.object(AIService,"call_openai",AsyncMock()) as call:
            result=await AIService.answer_question("What is the capital of Kenya?",[],"openai","synthetic-key")
        self.assertEqual(call.await_count,0)
        self.assertEqual(result.evidence,[])
