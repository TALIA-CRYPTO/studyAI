"""Phase 4C regressions use only disposable SQLite and synthetic accounts."""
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


class StudyFeatureTests(unittest.TestCase):
    def setUp(self):
        _windows.clear()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=Path(tmp.name)/"test.db"
        for p in (patch.object(database,"DB_PATH",str(self.db)),
                  patch.dict(os.environ,{"STUDYAI_ENABLE_CLOUD":"0","STUDYAI_ANSWER_FEEDBACK":"1","STUDYAI_SPACED_REPETITION":"1"})):
            p.start();self.addCleanup(p.stop)
        database.init_db()
        self.alice=self.account("featurealice")
        self.bob=self.account("featurebob")

    def account(self,name=None):
        client=TestClient(app,base_url="https://testserver",headers={"X-StudyAI-Request":"1"})
        self.addCleanup(client.close)
        if name:
            self.assertEqual(client.post("/api/auth/register",json={"username":name,"password":"synthetic-test-passphrase"}).status_code,201)
        return client

    def note(self,content="Chlorophyll is a pigment that absorbs light.",client=None,title="Synthetic"):
        r=(client or self.alice).post("/api/documents/notes",json={"title":title,"content":content})
        self.assertEqual(r.status_code,201,r.text)
        return r.json()["id"]

    def ask(self,client=None):
        r=(client or self.alice).post("/api/questions",json={"question":"What is chlorophyll?","provider":"local_simulated"})
        self.assertEqual(r.status_code,200)
        return r.json()

    def test_feedback_create_change_reload_and_withdraw(self):
        self.note()
        answer=self.ask()
        self.assertTrue(answer["feedback_enabled"])
        self.assertIsNone(answer["feedback"])
        url=f"/api/questions/{answer['id']}/feedback"
        for rating in ("helpful","incorrect_citation"):
            r=self.alice.put(url,json={"rating":rating})
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()["rating"],rating)
            self.assertEqual(self.alice.get("/api/questions").json()[0]["feedback"],rating)
        database.init_db()
        self.assertEqual(self.alice.get(url).json()["rating"],"incorrect_citation")
        self.assertEqual(self.alice.delete(url).status_code,200)
        self.assertIsNone(self.alice.get(url).json()["rating"])

    def test_feedback_isolation_validation_and_csrf(self):
        answer=self.ask()
        url=f"/api/questions/{answer['id']}/feedback"
        self.assertEqual(self.account().put(url,json={"rating":"helpful"}).status_code,401)
        self.assertEqual(self.bob.get(url).status_code,404)
        self.assertEqual(self.bob.put(url,json={"rating":"helpful"}).status_code,404)
        self.assertEqual(self.bob.delete(url).status_code,404)
        self.assertEqual(self.alice.put(url,json={"rating":"arbitrary text"}).status_code,422)
        self.assertEqual(self.alice.put(url,json={"rating":"helpful","user_id":2}).status_code,422)
        self.assertEqual(self.alice.put(url,json={"rating":"helpful"},headers={"X-StudyAI-Request":""}).status_code,403)
        self.assertEqual(self.alice.put(url,json={"rating":"incomplete"}).status_code,200)
        self.assertEqual(self.bob.get("/api/questions").json(),[])

    def test_feedback_cascade_and_feature_flag(self):
        question=self.ask()["id"]
        url=f"/api/questions/{question}/feedback"
        self.assertEqual(self.alice.put(url,json={"rating":"irrelevant"}).status_code,200)
        with patch.dict(os.environ,{"STUDYAI_ANSWER_FEEDBACK":"0"}):
            self.assertEqual(self.alice.get(url).status_code,404)
            self.assertFalse(self.alice.get("/api/questions").json()[0]["feedback_enabled"])
        self.assertEqual(self.alice.delete(f"/api/questions/{question}").status_code,200)
        with database.get_db() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM answer_feedback").fetchone()[0],0)
