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

    def create_review_deck(self,doc=None,client=None):
        client=client or self.alice
        doc=self.note() if doc is None else doc
        result=client.post(f"/api/reviews/documents/{doc}")
        self.assertEqual(result.status_code,200,result.text)
        return doc,result.json()

    def due(self,client=None):
        r=(client or self.alice).get("/api/reviews/due")
        self.assertEqual(r.status_code,200,r.text)
        return r.json()["cards"]

    def test_review_card_generation_is_idempotent_and_cited(self):
        doc,created=self.create_review_deck()
        self.assertEqual(created["created"],1)
        self.assertEqual(self.create_review_deck(doc)[1]["created"],0)
        cards=self.due()
        self.assertEqual(len(cards),1)
        card=cards[0]
        self.assertNotIn("answer",card)
        self.assertEqual(card["document_id"],doc)
        detail=self.alice.get(f"/api/reviews/cards/{card['id']}").json()
        self.assertEqual(detail["answer"],"Chlorophyll is a pigment that absorbs light.")
        self.assertEqual(detail["source"]["passages"][0]["quote"],detail["answer"])
        database.init_db()
        self.assertEqual(self.due()[0]["id"],card["id"])

    def test_review_schedule_with_controlled_clock_and_stale_revision(self):
        start=1_800_000_000
        with patch("app.services.reviews.now",return_value=start):
            self.create_review_deck()
            card=self.due()[0]
            url=f"/api/reviews/cards/{card['id']}/grade"
            r=self.alice.post(url,json={"rating":"again","revision":0})
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()["due_at"],start+600)
            self.assertEqual(r.json()["revision"],1)
            self.assertFalse(self.due())
            self.assertEqual(self.alice.post(url,json={"rating":"good","revision":0}).status_code,409)
            self.assertEqual(self.alice.post(url,json={"rating":"good","revision":1}).status_code,409)
        with patch("app.services.reviews.now",return_value=start+600):
            self.assertEqual(len(self.due()),1)
            result=self.alice.post(url,json={"rating":"good","revision":1})
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json()["due_at"],start+600+86400)
            self.assertEqual(result.json()["interval_days"],1)
            stats=self.alice.get("/api/reviews/overview").json()
            self.assertEqual(stats["total"],1)
            self.assertEqual(stats["due"],0)
            self.assertEqual(stats["reviewed"],1)
            self.assertEqual(stats["reviewed_today"],1)
            self.assertEqual(stats["subjects"][0]["category"],"General")
        with patch("app.services.reviews.now",return_value=start+600+86400):
            result=self.alice.post(url,json={"rating":"easy","revision":2})
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json()["interval_days"],4)

    def test_review_isolation_flag_and_validation(self):
        doc,_=self.create_review_deck()
        card=self.due()[0]
        url=f"/api/reviews/cards/{card['id']}"
        self.assertEqual(self.bob.post(f"/api/reviews/documents/{doc}").status_code,404)
        self.assertEqual(self.bob.get(url).status_code,404)
        self.assertEqual(self.bob.post(url+"/grade",json={"rating":"good","revision":0}).status_code,404)
        self.assertEqual(self.account().get(url).status_code,401)
        self.assertEqual(self.due(self.bob),[])
        self.assertEqual(self.bob.get("/api/reviews/overview").json()["total"],0)
        for data in ({"rating":"great","revision":0},{"rating":"good","revision":True},{"rating":"good","revision":0,"due_at":0}):
            self.assertEqual(self.alice.post(url+"/grade",json=data).status_code,422)
        self.assertEqual(self.alice.post(url+"/grade",json={"rating":"good","revision":0},headers={"X-StudyAI-Request":""}).status_code,403)
        with patch.dict(os.environ,{"STUDYAI_SPACED_REPETITION":"0"}):
            self.assertEqual(self.alice.get("/api/reviews/overview").status_code,404)
            self.assertFalse(self.alice.get("/api/settings").json()["spaced_repetition_enabled"])
            self.assertEqual(self.alice.post(f"/api/documents/{doc}/flashcards").status_code,200)

    def test_stale_and_deleted_card_is_not_returned_or_gradable(self):
        doc,_=self.create_review_deck()
        card=self.due()[0]
        with database.get_db() as conn:
            conn.execute("UPDATE document_chunks SET content='Different synthetic text.' WHERE id=?",(card["chunk_id"],))
        self.assertEqual(self.due(),[])
        self.assertEqual(self.alice.get(f"/api/reviews/cards/{card['id']}").status_code,404)
        self.assertEqual(self.alice.post(f"/api/reviews/cards/{card['id']}/grade",json={"rating":"good","revision":0}).status_code,404)
        self.assertEqual(self.alice.delete(f"/api/documents/{doc}").status_code,200)
        with database.get_db() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM review_cards").fetchone()[0],0)

    def test_concurrent_generation_and_grading_are_not_duplicated(self):
        from concurrent.futures import ThreadPoolExecutor
        doc=self.note()
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda _:self.alice.post(f"/api/reviews/documents/{doc}"),range(2)))
        self.assertTrue(all(r.status_code==200 for r in responses))
        self.assertEqual(sum(r.json()["created"] for r in responses),1)
        card=self.due()[0]
        url=f"/api/reviews/cards/{card['id']}/grade"
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda _:self.alice.post(url,json={"rating":"hard","revision":0}),range(2)))
        self.assertEqual(sorted(r.status_code for r in responses),[200,409])
        self.assertEqual(self.alice.get(url.removesuffix("/grade")).json()["revision"],1)

    def test_review_deck_has_bounded_generation_and_due_page(self):
        doc=self.note("\n".join(f"Term {i} is a distinct synthetic definition for sample number {i}." for i in range(25)))
        _,result=self.create_review_deck(doc)
        self.assertEqual(result["created"],10)
        r=self.alice.get("/api/reviews/due",params={"limit":3})
        self.assertEqual(len(r.json()["cards"]),3)
        self.assertEqual(self.alice.get("/api/reviews/due",params={"limit":1000}).status_code,422)


class AdditiveMigrationTests(unittest.TestCase):
    def test_existing_question_survives_additive_migrations(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(database,"DB_PATH",str(Path(tmp)/"old.db")):
            # Representative pre-4C question table from the previous schema.
            with sqlite3.connect(database.DB_PATH) as conn:
                conn.execute("""CREATE TABLE questions(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER DEFAULT 1,
                    question TEXT NOT NULL,answer TEXT NOT NULL,sources TEXT DEFAULT '[]',model_used TEXT DEFAULT 'StudyAI Engine',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
                conn.execute("INSERT INTO questions(user_id,question,answer) VALUES(501,'Synthetic prior question','Synthetic prior answer')")
                original=conn.execute("SELECT * FROM questions").fetchone()
            for _ in range(2):
                database.init_db()
            with sqlite3.connect(database.DB_PATH) as conn:
                self.assertEqual(conn.execute("SELECT * FROM questions").fetchone(),original)
                self.assertEqual(conn.execute("SELECT count(*) FROM answer_feedback").fetchone()[0],0)
                self.assertEqual(conn.execute("SELECT count(*) FROM review_cards").fetchone()[0],0)
