"""Regression tests for the evaluation instrumentation, not just the RAG engine."""
import unittest
from tests.rag_cases import TOPICS, cases_for, corpus
from tests.evaluate_expanded import assess, metrics, ABSTAIN


class EvaluationTests(unittest.TestCase):
    def test_splits_are_disjoint_and_cases_unique(self):
        cases=[case for i,t in enumerate(TOPICS) for case in cases_for(t,i)]
        self.assertEqual(len(cases),100)
        self.assertEqual(len({r["id"] for r in cases}),100)
        self.assertEqual(len({r["question"] for r in cases}),100)
        dev={r["id"].rsplit("-",1)[0] for r in cases if r["split"]=="development"}
        held={r["id"].rsplit("-",1)[0] for r in cases if r["split"]=="held_out"}
        self.assertEqual((len(dev),len(held)),(7,3))
        self.assertFalse(dev&held)
        for i,t in enumerate(TOPICS):
            docs=corpus(t)
            for case in cases_for(t,i):
                for source,fact in case["expected"].items():
                    self.assertIn(fact,docs[source])

    def setUp(self):
        self.chunks={1:{"document_id":10,"chunk_index":0,"page_number":1,"document_title":"Synthetic","content":"An exact fact."}}
        self.citation={"chunk_id":1,"document_id":10,"chunk_index":0,"page_number":1,"document_title":"Synthetic","snippet":"An exact fact."}
        self.case={"expected":{"primary":"An exact fact."}}
        self.ids={10:"primary"}

    def test_citations_must_be_retrieved_used_and_metadata_correct(self):
        response={"answer":"### Evidence from your study materials\n\n* An exact fact. [Source 1]","sources":[self.citation]}
        row=assess(self.case,[self.citation],response,self.chunks,self.ids)
        self.assertTrue(row["all_facts"])
        self.assertEqual(row["valid_used_citations"],1)
        row=assess(self.case,[],response,self.chunks,self.ids)
        self.assertFalse(row["all_facts"])
        self.assertEqual(row["valid_used_citations"],0)
        changed=dict(self.citation,page_number=2)
        row=assess(self.case,[self.citation],dict(response,sources=[changed]),self.chunks,self.ids)
        self.assertEqual(row["valid_used_citations"],0)

    def test_abstention_and_apparent_foreign_access(self):
        case={"expected":{}}
        row=assess(case,[],{"answer":ABSTAIN,"sources":[]},self.chunks,self.ids)
        self.assertTrue(row["abstained"])
        self.assertFalse(row["foreign"])
        row=assess(case,[dict(self.citation,document_id=999)],
                   {"answer":"PRIVATE-BEACON-TEST","sources":[]},self.chunks,self.ids)
        self.assertTrue(row["foreign"])
        self.assertTrue(row["marker_leak"])
        self.assertFalse(row["abstained"])

    def test_unstructured_hallucination_counts_as_unsupported(self):
        row=assess(self.case,[],{"answer":"Unsupported prose.","sources":[]},self.chunks,self.ids)
        self.assertEqual(row["claims"],1)
        self.assertEqual(row["supported_claims"],0)

    def test_multi_document_requires_all_facts(self):
        case={"expected":{"primary":"An exact fact.","related":"Other fact."}}
        row=assess(case,[self.citation],{"answer":"* An exact fact. [Source 1]","sources":[self.citation]},self.chunks,self.ids)
        self.assertFalse(row["all_facts"])
        self.assertEqual(row["matched_facts"],1)
        m=metrics([dict(row,latency_ms=1)])
        self.assertEqual(m["all_expected_facts_present"],0)
        self.assertEqual(m["expected_source_recall_at_4"],.5)


    def test_conflict_notice_without_two_distinct_supported_citations_is_not_exempt(self):
        from app.services.conflicts import CONFLICT_NOTICE
        row=assess(self.case,[self.citation],{"answer":CONFLICT_NOTICE+"\n* An exact fact. [Source 1]","sources":[self.citation]},self.chunks,self.ids)
        self.assertFalse(row["conflict_notice"])
        self.assertEqual(row["claims"],2)
        self.assertEqual(row["supported_claims"],1)
