"""Phase 4B regression tests using unseen synthetic examples, no real user data."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import database
from app.main import app
from app.security import _windows


class Phase4BTests(unittest.TestCase):
    def setUp(self):
        _windows.clear()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (patch.object(database,"DB_PATH",str(Path(tmp.name)/"test.db")),
                  patch.dict(os.environ,{"STUDYAI_ENABLE_CLOUD":"0","STUDYAI_SEMANTIC_RETRIEVAL":"1",
                     "STUDYAI_MULTI_DOCUMENT":"0","STUDYAI_CONTRADICTIONS":"0","STUDYAI_STRICT_ABSTENTION":"0",
                     "STUDYAI_SOURCE_VERIFICATION":"1"})):
            p.start(); self.addCleanup(p.stop)
        database.init_db()
        self.client=self.account("ragstudent")

    def account(self,username):
        c=TestClient(app,base_url="https://testserver",headers={"X-StudyAI-Request":"1"})
        self.addCleanup(c.close)
        self.assertEqual(c.post("/api/auth/register",json={"username":username,"password":"synthetic-test-passphrase"}).status_code,201)
        return c

    def note(self,title,content,client=None,category="General"):
        r=(client or self.client).post("/api/documents/notes",json={"title":title,"content":content,"category":category})
        self.assertEqual(r.status_code,201,r.text)
        return r.json()["id"]

    def ask(self,q,**kwargs):
        r=self.client.post("/api/questions",json={"question":q,"provider":"local_simulated",**kwargs})
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    def test_paraphrase_retrieves_and_cites_owned_exact_evidence(self):
        fact="The perimeter of a rectangle equals the sum of its four sides."
        wanted=self.note("Geometry",fact)
        self.note("Distractor","A rectangle can contain a diagonal line.")
        q="How do you calculate the distance around a rectangle?"
        r=self.client.get("/api/search",params={"q":q,"top_k":1,"mode":"hybrid"}).json()
        self.assertEqual(r["results"][0]["document_id"],wanted)
        answer=self.ask(q)
        self.assertIn(fact,answer["answer"])
        self.assertEqual([s["document_id"] for s in answer["sources"]],[wanted])
        proof=self.client.get(f"/api/questions/{answer['id']}/sources/{answer['sources'][0]['chunk_id']}")
        self.assertEqual(proof.status_code,200)
        self.assertEqual(proof.json()["passages"][0]["quote"],fact)

    def test_synonym_does_not_bypass_owner_or_filters(self):
        other=self.account("differentstudent")
        self.note("Foreign","A perimeter is the distance around a rectangle.",other)
        own=self.note("Own","The perimeter of a triangle equals the sum of its sides.",category="Math")
        q="What is the distance around a triangle?"
        result=self.client.get("/api/search",params={"q":q,"category":"Math","top_k":1}).json()
        self.assertEqual([r["document_id"] for r in result["results"]],[own])
        self.assertEqual(self.client.get("/api/search",params={"q":q,"category":"Science"}).json()["results"],[])
        self.assertEqual(self.client.get("/api/search",params={"q":"rectangle perimeter","document_id":own+900}).json()["results"],[])

    def test_semantic_flag_off_keeps_previous_behavior(self):
        self.note("Geometry","The perimeter of a rectangle equals the sum of its four sides.")
        with patch.dict(os.environ,{"STUDYAI_SEMANTIC_RETRIEVAL":"0"}):
            result=self.ask("What is the distance around a rectangle?")
            self.assertFalse(result["sources"])

    def test_multi_document_recovers_disjoint_subquestions(self):
        a=self.note("Cell division","Mitosis is cell division producing genetically identical daughter cells.")
        b=self.note("Protein production","Ribosomes build proteins by translating messenger RNA.")
        for i in range(4):
            self.note(f"Other protein note {i}",f"Ribosomes build proteins in cells. Synthetic detail number {i}.")
        with patch.dict(os.environ,{"STUDYAI_MULTI_DOCUMENT":"1"}):
            question="What is mitosis and how do ribosomes build proteins?"
            result=self.ask(question)
            docs={s["document_id"] for s in result["sources"]}
            self.assertIn(a,docs)
            self.assertIn(b,docs)
            self.assertIn("Mitosis is cell division",result["answer"])
            self.assertIn("translating messenger RNA",result["answer"])
            retrieval=self.client.get("/api/search",params={"q":question,"top_k":4}).json()["results"]
            self.assertTrue({a,b}<={r["document_id"] for r in retrieval})

    def test_multi_document_requires_evidence_for_all_clauses(self):
        self.note("Cell division","Mitosis is cell division producing genetically identical daughter cells.")
        self.note("Other topic","Ribosomes build proteins by translating messenger RNA.")
        with patch.dict(os.environ,{"STUDYAI_MULTI_DOCUMENT":"1"}):
            result=self.ask("What is mitosis and what is the lunar surface temperature?")
            self.assertEqual(result["sources"],[])
            self.assertIn("couldn't find enough information",result["answer"])

    def test_multidocument_respects_filters_when_second_fact_is_excluded(self):
        self.note("Cell division","Mitosis is cell division producing genetically identical daughter cells.",category="Biology")
        self.note("Protein production","Ribosomes build proteins by translating messenger RNA.",category="Other")
        with patch.dict(os.environ,{"STUDYAI_MULTI_DOCUMENT":"1"}):
            result=self.ask("What is mitosis and how do ribosomes build proteins?",category="Biology")
            self.assertEqual(result["sources"],[])

    def test_semantic_preserves_exact_context_and_normalized_stop_words(self):
        self.note("Landforms","Weathering breaks nearby rocks down. Erosion wears away rock and soil.")
        self.assertIn("wears away rock and soil",self.ask("What does erosion do?")["answer"])
        self.note("Transactions","Isolation prevents concurrent transactions from interfering. Durability means committed changes survive a crash.")
        self.assertIn("survive a crash",self.ask("What is durability in transactions?")["answer"])

    def test_conflicting_numeric_claims_are_both_cited_and_flagged(self):
        a=self.note("Measurement A","The synthetic reactor operating temperature is 80 degrees Celsius.")
        b=self.note("Measurement B","The synthetic reactor operating temperature is 95 degrees Celsius.")
        with patch.dict(os.environ,{"STUDYAI_CONTRADICTIONS":"1"}):
            result=self.ask("What is the reactor operating temperature?")
            self.assertEqual({a,b},{s["document_id"] for s in result["sources"]})
            self.assertIn("may disagree",result["answer"])
            self.assertIn("80 degrees Celsius",result["answer"])
            self.assertIn("95 degrees Celsius",result["answer"])
            for source in result["sources"]:
                self.assertEqual(self.client.get(f"/api/questions/{result['id']}/sources/{source['chunk_id']}").status_code,200)
            self.assertIn("may disagree",self.client.get("/api/questions").json()[0]["answer"])

    def test_explicit_comparison_requires_two_sources(self):
        self.note("Specification A","The synthetic sensor operating interval is 20 milliseconds.")
        with patch.dict(os.environ,{"STUDYAI_CONTRADICTIONS":"1","STUDYAI_MULTI_DOCUMENT":"1"}):
            result=self.ask("Compare the current and older sensor operating intervals.")
            self.assertEqual(result["sources"],[])
            self.assertIn("couldn't find enough information",result["answer"])

    def test_complementary_and_equivalent_evidence_not_flagged_as_conflict(self):
        self.note("Note A","The synthetic sensor operating interval is 20 milliseconds.")
        self.note("Note B","The synthetic sensor operating interval equals 20 milliseconds.")
        self.note("Complement","The synthetic sensor reset delay is 40 milliseconds.")
        with patch.dict(os.environ,{"STUDYAI_CONTRADICTIONS":"1"}):
            result=self.ask("What is the sensor operating interval?")
            self.assertNotIn("may disagree",result["answer"])
            self.assertNotIn("reset delay",result["answer"])

    def test_explicit_version_comparison_preserves_categorical_claims(self):
        a=self.note("Version A","The current synthetic compiler emits native machine code.")
        b=self.note("Version B","An older synthetic compiler emits bytecode.")
        with patch.dict(os.environ,{"STUDYAI_CONTRADICTIONS":"1","STUDYAI_MULTI_DOCUMENT":"1"}):
            result=self.ask("Compare the current and older compiler output.")
            self.assertEqual({a,b},{s["document_id"] for s in result["sources"]})
            self.assertIn("may disagree",result["answer"])

    def test_abstains_when_requested_measurement_not_in_excerpt(self):
        self.note("Geometry","For a triangle, the area equals half the base multiplied by its height.")
        self.note("Physics","Force equals mass multiplied by acceleration.")
        with patch.dict(os.environ,{"STUDYAI_STRICT_ABSTENTION":"1"}):
            for question in ("What is the triangle height in centimetres?","What is the object's mass in kilograms?"):
                result=self.ask(question)
                self.assertEqual(result["sources"],[])
                self.assertIn("couldn't find enough information",result["answer"])

    def test_accepts_supported_explicit_measurement_and_rejects_wrong_entity(self):
        a=self.note("Measurements","The synthetic Prism beam length is 12 centimetres.")
        self.note("Distractor","The synthetic Onyx beam length is 18 centimetres.")
        with patch.dict(os.environ,{"STUDYAI_STRICT_ABSTENTION":"1"}):
            answer=self.ask("What is the Prism beam length in centimetres?")
            self.assertIn("12 centimetres",answer["answer"])
            self.assertEqual({s["document_id"] for s in answer["sources"]},{a})
            self.assertFalse(self.ask("What is the Topaz beam length in centimetres?")["sources"])

    def test_polarity_and_missing_numeric_values_fail_closed(self):
        self.note("Policy","The synthetic editor allows automatic backups.")
        self.note("Math","The perimeter of a rectangle equals the sum of its sides.")
        with patch.dict(os.environ,{"STUDYAI_STRICT_ABSTENTION":"1"}):
            self.assertFalse(self.ask("What does the editor not allow?")["sources"])
            self.assertFalse(self.ask("How many centimetres is the perimeter of a rectangle?")["sources"])

    def test_multifacet_measurements_require_matching_units_per_facet(self):
        self.note("Lab A","The synthetic Prism beam length is 12 centimetres.")
        self.note("Lab B","The synthetic Prism beam mass is proportional to its volume.")
        with patch.dict(os.environ,{"STUDYAI_STRICT_ABSTENTION":"1","STUDYAI_MULTI_DOCUMENT":"1"}):
            result=self.ask("What is the Prism beam length in centimetres and what is its mass in kilograms?")
            self.assertEqual(result["sources"],[])

    def test_speed_does_not_prove_velocity_vector(self):
        self.note("Motion","The synthetic car speed is 12 metres per second.")
        with patch.dict(os.environ,{"STUDYAI_STRICT_ABSTENTION":"1"}):
            self.assertFalse(self.ask("What is the car velocity?")["sources"])

    def test_requirements_match_explicit_obligation_in_multifacet_question(self):
        a=self.note("Sampling","The synthetic instrument sampling interval is 10 seconds.")
        b=self.note("Storage","The synthetic instrument must be stored in a dry enclosure.")
        with patch.dict(os.environ,{"STUDYAI_MULTI_DOCUMENT":"1","STUDYAI_STRICT_ABSTENTION":"1"}):
            result=self.ask("Give the instrument sampling interval and storage requirements.")
            self.assertEqual({a,b},{s["document_id"] for s in result["sources"]})

    def test_cloud_cannot_remove_conflicting_evidence_or_bypass_abstention(self):
        import asyncio
        import json
        from unittest.mock import AsyncMock
        from app.services.ai import AIService
        facts=["The synthetic motor operating temperature is 40 degrees Celsius.","The synthetic motor operating temperature is 65 degrees Celsius."]
        chunks=[{"chunk_id":i+1,"document_id":i+1,"document_title":"Synthetic","page_number":1,"chunk_index":0,
                 "score":.9,"content":fact} for i,fact in enumerate(facts)]
        with patch.dict(os.environ,{"STUDYAI_CONTRADICTIONS":"1","STUDYAI_STRICT_ABSTENTION":"1"}), patch.object(AIService,"call_openai",AsyncMock(return_value=json.dumps({"selected":[{"source_id":1,"quote":facts[0]}]}))) as call:
            result=asyncio.run(AIService.answer_question("What is the motor operating temperature?",chunks,"openai","synthetic-key"))
            self.assertTrue(result.conflict)
            self.assertEqual(len(result.evidence),2)
            self.assertEqual(call.await_count,1)
            missing=asyncio.run(AIService.answer_question("What is the motor mass in kilograms?",chunks,"openai","synthetic-key"))
            self.assertFalse(missing.evidence)
            self.assertEqual(call.await_count,1)

    def test_ordinary_preposition_does_not_imply_electrical_unit(self):
        self.note("Computing","Computer memory stores information for processing.")
        with patch.dict(os.environ,{"STUDYAI_STRICT_ABSTENTION":"1"}):
            self.assertIn("stores information",self.ask("What is memory in a computer?")["answer"])

    def test_overlapping_distinct_excerpts_keep_both_exact_citations(self):
        self.note("Science","Dark matter contains unknown particles. matter contains unknown particles.")
        data=self.ask("What particles does matter contain?")
        self.assertEqual(len(data["sources"]),1)
        self.assertEqual(set(data["sources"][0]["snippet"].splitlines()),
                         {"Dark matter contains unknown particles.","matter contains unknown particles."})
        proof=self.client.get(f"/api/questions/{data['id']}/sources/{data['sources'][0]['chunk_id']}")
        self.assertEqual(proof.status_code,200)
        self.assertEqual(len(proof.json()["passages"]),2)
