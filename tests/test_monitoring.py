"""Opt-in, bounded aggregate metrics; no live provider or private data."""
import asyncio
import httpx
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import database
from app.main import app
from app.security import _windows
from app.services.ai import AIService


class MonitoringTests(unittest.TestCase):
    def setUp(self):
        from app.monitoring import metrics
        self.metrics=metrics
        metrics.reset()
        self.addCleanup(metrics.reset)
        _windows.clear()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (patch.object(database,"DB_PATH",str(Path(tmp.name)/"test.db")),
                  patch.dict(os.environ,{"STUDYAI_MONITORING":"1","STUDYAI_ENABLE_CLOUD":"0","STUDYAI_OPENAI_INPUT_USD_PER_MILLION":"","STUDYAI_OPENAI_OUTPUT_USD_PER_MILLION":""})):
            p.start();self.addCleanup(p.stop)
        database.init_db()
        self.client=TestClient(app,base_url="https://testserver",headers={"X-StudyAI-Request":"1"})
        self.addCleanup(self.client.close)
        self.assertEqual(self.client.post("/api/auth/register",json={"username":"private-monitor-user","password":"synthetic-monitor-password"}).status_code,201)

    def post_note(self):
        return self.client.post("/api/documents/notes",json={"title":"PRIVATE-TITLE","content":"Chlorophyll absorbs light in PRIVATE-CONTENT chloroplasts."})

    def ask(self,question):
        return self.client.post("/api/questions",json={"question":question,"provider":"local_simulated"})

    def test_disabled_no_metrics_recorded(self):
        with patch.dict(os.environ,{"STUDYAI_MONITORING":"0"}):
            self.assertEqual(self.post_note().status_code,201)
            self.assertEqual(self.ask("What is chlorophyll?").status_code,200)
            self.assertEqual(sum(self.metrics.snapshot()["counters"].values()),0)
            self.assertEqual(self.metrics.snapshot()["timings"],{})

    def test_aggregates_only_counts_latencies_abstentions_and_storage_error(self):
        self.assertEqual(self.post_note().status_code,201)
        self.assertEqual(self.client.get("/api/search?q=chlorophyll").status_code,200)
        self.assertEqual(self.ask("What is chlorophyll?").status_code,200)
        self.assertEqual(self.ask("What is PRIVATE-QUESTION unknown fictional cipher?").status_code,200)
        with patch("app.routes.documents.prepare_chunks",side_effect=sqlite3.OperationalError("database is locked")):
            self.assertEqual(self.post_note().status_code,503)
        snapshot=self.metrics.snapshot()
        c=snapshot["counters"]
        self.assertEqual(c["request_note_2xx"],1)
        self.assertEqual(c["request_note_5xx"],1)
        self.assertEqual(c["request_question_2xx"],2)
        self.assertEqual(c["answers"],2)
        self.assertEqual(c["abstentions"],1)
        self.assertEqual(c["sqlite_busy"],1)
        self.assertEqual(snapshot["timings"]["retrieval"]["count"],3)
        self.assertEqual(snapshot["timings"]["answer_generation"]["count"],2)
        self.assertEqual(snapshot["cloud"]["estimated_cost_usd"],0)
        with self.assertLogs("uvicorn.error.studyai_metrics",level="INFO") as log:
            self.metrics.emit()
        output=json.dumps(snapshot)+" ".join(log.output)
        for secret in ("private-monitor-user","synthetic-monitor-password","PRIVATE-TITLE","PRIVATE-CONTENT","PRIVATE-QUESTION","database is locked","chlorophyll"):
            self.assertNotIn(secret,output)
        self.assertEqual(self.client.get("/api/metrics").status_code,404)

    def test_only_fixed_labels_and_bounded_samples(self):
        for i in range(1024):
            self.metrics.observe("retrieval",i/1000)
            self.metrics.observe("private"+str(i),1)
            self.metrics.increment("private"+str(i))
        report=self.metrics.snapshot()
        self.assertEqual(set(report["timings"]),{"retrieval"})
        self.assertEqual(report["timings"]["retrieval"]["count"],1024)
        self.assertEqual(report["timings"]["retrieval"]["sample_count"],512)
        self.assertTrue(all(not k.startswith("private") for k in report["counters"]))

    def test_provider_attempt_timeout_and_usage_without_keys_or_prices(self):
        real=httpx.AsyncClient
        def handler(req):
            return httpx.Response(200,json={"choices":[{"message":{"content":"mocked"}}],"usage":{"prompt_tokens":10,"completion_tokens":5}})
        with patch("app.services.ai.httpx.AsyncClient",side_effect=lambda **kw:real(transport=httpx.MockTransport(handler),**kw)):
            self.assertEqual(asyncio.run(AIService.call_openai("PRIVATE-PROMPT","PRIVATE-API-KEY")),"mocked")
        cloud=self.metrics.snapshot()["cloud"]
        self.assertEqual(cloud["openai"]["attempts"],1)
        self.assertEqual(cloud["openai"]["input_tokens"],10)
        self.assertEqual(cloud["openai"]["output_tokens"],5)
        self.assertIsNone(cloud["estimated_cost_usd"])
        def fail(req):
            raise httpx.ReadTimeout("PRIVATE-ERROR",request=req)
        with patch("app.services.ai.httpx.AsyncClient",side_effect=lambda **kw:real(transport=httpx.MockTransport(fail),**kw)):
            self.assertIsNone(asyncio.run(AIService.call_gemini("PRIVATE-PROMPT","PRIVATE-API-KEY")))
        snapshot=self.metrics.snapshot()
        self.assertEqual(snapshot["cloud"]["gemini"]["attempts"],1)
        self.assertEqual(snapshot["cloud"]["gemini"]["timeouts"],1)
        self.assertEqual(snapshot["cloud"]["gemini"]["unknown_usage_attempts"],1)
        self.assertNotIn("PRIVATE-",json.dumps(snapshot))


    def test_retry_counts_and_optional_cost_estimate(self):
        real=httpx.AsyncClient
        responses=[httpx.Response(503),httpx.Response(200,json={"choices":[{"message":{"content":"mocked"}}],"usage":{"prompt_tokens":1000,"completion_tokens":500}})]
        def handler(req):
            return responses.pop(0)
        with patch("app.services.ai.httpx.AsyncClient",side_effect=lambda **kw:real(transport=httpx.MockTransport(handler),**kw)), patch.dict(os.environ,{"STUDYAI_OPENAI_INPUT_USD_PER_MILLION":"1","STUDYAI_OPENAI_OUTPUT_USD_PER_MILLION":"2"}):
            self.assertEqual(asyncio.run(AIService.call_openai("synthetic","synthetic-key")),"mocked")
            cloud=self.metrics.snapshot()["cloud"]
            self.assertEqual(cloud["openai"]["attempts"],2)
            self.assertEqual(cloud["openai"]["unknown_usage_attempts"],1)
            self.assertIsNone(cloud["estimated_cost_usd"])
            self.metrics.reset()
            self.metrics.provider_attempt("openai")
            self.metrics.provider_result("openai",{"usage":{"prompt_tokens":1000,"completion_tokens":500}})
            self.assertAlmostEqual(self.metrics.snapshot()["cloud"]["estimated_cost_usd"],.002)

    def test_rejected_upload_status_does_not_store_user_data(self):
        r=self.client.post("/api/documents/upload",files={"file":("PRIVATE-FILENAME.exe",b"PRIVATE-FILE-BYTES")})
        self.assertEqual(r.status_code,400)
        data=self.metrics.snapshot()
        self.assertEqual(data["counters"]["request_upload_4xx"],1)
        self.assertNotIn("PRIVATE-",json.dumps(data))
