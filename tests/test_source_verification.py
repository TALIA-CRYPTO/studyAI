"""Source verification requires both the caller's saved answer and live owned evidence."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import database
from app.main import app
from app.security import _windows


class SourceVerificationTests(unittest.TestCase):
    def setUp(self):
        _windows.clear()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (patch.object(database,"DB_PATH",str(Path(tmp.name)/"test.db")),
                  patch.dict(os.environ,{"STUDYAI_SOURCE_VERIFICATION":"1","STUDYAI_ENABLE_CLOUD":"0"})):
            p.start(); self.addCleanup(p.stop)
        database.init_db()
        self.alice=self.client("proofalice")
        self.bob=self.client("proofbob")
        self.doc=self.note(self.alice,"Evidence","Background sentence. Chlorophyll absorbs light in chloroplasts. Follow-up sentence.")
        self.answer=self.ask(self.alice,"What is chlorophyll?")
        self.assertTrue(self.answer["sources"])
        self.source=self.answer["sources"][0]
        self.url=f"/api/questions/{self.answer['id']}/sources/{self.source['chunk_id']}"

    def client(self,name=None):
        c=TestClient(app,base_url="https://testserver",headers={"X-StudyAI-Request":"1"})
        self.addCleanup(c.close)
        if name:
            self.assertEqual(c.post("/api/auth/register",json={"username":name,"password":"synthetic-test-passphrase"}).status_code,201)
        return c

    def note(self,c,title,content):
        r=c.post("/api/documents/notes",json={"title":title,"content":content})
        self.assertEqual(r.status_code,201)
        return r.json()["id"]

    def ask(self,c,q):
        r=c.post("/api/questions",json={"question":q,"provider":"local_simulated"})
        self.assertEqual(r.status_code,200)
        return r.json()

    def test_returns_exact_quote_context_and_location(self):
        self.assertTrue(self.answer["source_verification_enabled"])
        self.assertTrue(self.alice.get("/api/questions").json()[0]["source_verification_enabled"])
        r=self.alice.get(self.url)
        self.assertEqual(r.status_code,200)
        self.assertIn("no-store",r.headers["cache-control"])
        data=r.json()
        self.assertEqual(data["document_id"],self.doc)
        self.assertEqual(data["chunk_id"],self.source["chunk_id"])
        self.assertEqual(data["page_number"],1)
        self.assertEqual(data["passages"],[{"before":"Background sentence. ","quote":"Chlorophyll absorbs light in chloroplasts.","after":" Follow-up sentence.","before_truncated":False,"after_truncated":False}])

    def test_disabled_default_flag(self):
        with patch.dict(os.environ,{"STUDYAI_SOURCE_VERIFICATION":"0"}):
            self.assertEqual(self.alice.get(self.url).status_code,404)
            self.assertFalse(self.ask(self.alice,"What is chlorophyll?")["source_verification_enabled"])

    def test_cross_tenant_and_uncited_chunk_denied(self):
        self.assertEqual(self.client().get(self.url).status_code,401)
        self.assertEqual(self.bob.get(self.url).status_code,404)
        other=self.note(self.bob,"Private","Synthetic private evidence about a red flower.")
        own_other=self.note(self.alice,"Other","Synthetic unrelated note.")
        for doc in (other,own_other):
            with database.get_db() as conn:
                key=conn.execute("SELECT id FROM document_chunks WHERE document_id=?",(doc,)).fetchone()[0]
            self.assertEqual(self.alice.get(f"/api/questions/{self.answer['id']}/sources/{key}").status_code,404)
        # Even a malformed historical record claiming a foreign citation cannot make it accessible.
        with database.get_db() as conn:
            foreign=conn.execute("SELECT id,document_id,chunk_index,page_number,content FROM document_chunks WHERE document_id=?",(other,)).fetchone()
            forged=dict(self.source,chunk_id=foreign["id"],document_id=other,document_title="Private",snippet=foreign["content"])
            conn.execute("UPDATE questions SET sources=?,answer=? WHERE id=?",(json.dumps([forged]),f"* {foreign['content']} [Source {foreign['id']}]",self.answer["id"]))
        self.assertEqual(self.alice.get(f"/api/questions/{self.answer['id']}/sources/{foreign['id']}").status_code,404)

    def test_deleted_stale_and_not_actually_used_citation_denied(self):
        with database.get_db() as conn:
            conn.execute("UPDATE questions SET answer='Historical answer without used source' WHERE id=?",(self.answer["id"],))
        self.assertEqual(self.alice.get(self.url).status_code,404)
        fresh=self.ask(self.alice,"What is chlorophyll?")
        url=f"/api/questions/{fresh['id']}/sources/{self.source['chunk_id']}"
        with database.get_db() as conn:
            conn.execute("UPDATE document_chunks SET content='Changed content' WHERE id=?",(self.source["chunk_id"],))
        self.assertEqual(self.alice.get(url).status_code,404)
        self.assertEqual(self.alice.delete(f"/api/documents/{self.doc}").status_code,200)
        self.assertEqual(self.alice.get(url).status_code,404)

    def test_context_is_bounded_for_legacy_chunk(self):
        quote=self.source["snippet"]
        with database.get_db() as conn:
            conn.execute("UPDATE document_chunks SET content=? WHERE id=?",("a"*4000+quote+"b"*4000,self.source["chunk_id"]))
        p=self.alice.get(self.url).json()["passages"][0]
        self.assertLessEqual(len(p["before"]),400)
        self.assertLessEqual(len(p["after"]),400)
        self.assertTrue(p["before_truncated"] and p["after_truncated"])
        self.assertEqual(p["quote"],quote)

    def test_deleted_question_denies_source(self):
        self.assertEqual(self.alice.delete(f"/api/questions/{self.answer['id']}").status_code,200)
        self.assertEqual(self.alice.get(self.url).status_code,404)
