import os,unittest
from unittest.mock import patch
from app.services.ai import AIService
from app.services.semantic import concepts
from app.services.abstention import eligible

class EvidenceRefinementTests(unittest.TestCase):
    def setUp(self):
        p=patch.dict(os.environ,{'STUDYAI_SEMANTIC_RETRIEVAL':'1','STUDYAI_MULTI_DOCUMENT':'1','STUDYAI_STRICT_ABSTENTION':'1','STUDYAI_EVIDENCE_REFINEMENT':'1'})
        p.start();self.addCleanup(p.stop)

    def test_explicit_arithmetic_relation_is_formula_evidence(self):
        quote='Daro circuit power equals voltage multiplied by current.'
        self.assertIn('equation',concepts(quote))
        self.assertIn('product',concepts(quote))
        self.assertTrue(eligible('What formula describes circuit power?',quote))

    def test_formula_request_rejects_unrelated_or_missing_formula(self):
        self.assertFalse(eligible('What formula describes circuit power?','Circuit power is important for electronics.'))
        self.assertFalse(eligible('What formula describes Solin angular frequency?','Daro circuit power equals voltage multiplied by current.'))
        self.assertFalse(eligible('What is Daro circuit power in watts?','Daro circuit power equals voltage multiplied by current.'))
        self.assertNotIn('equation',concepts('The two boxes are equal in colour.'))

    def test_flag_off_leaves_prior_semantics(self):
        with patch.dict(os.environ,{'STUDYAI_EVIDENCE_REFINEMENT':'0'}):
            self.assertNotIn('equation',concepts('Power equals voltage multiplied by current.'))

    def test_multi_facet_tie_prefers_independently_relevant_passage(self):
        from app.services.semantic import clause_queries,clause_parts
        question="Give Lira cylinder volume and formula for mass."
        chunks=[
            {"chunk_id":1,"document_id":1,"score":.8,"content":"The Lira cylinder volume is 5 litres."},
            {"chunk_id":2,"document_id":2,"score":.99,"content":"The Lira cylinder mass equals density multiplied by volume."},
        ]
        selected=AIService.select_multi_evidence(clause_queries(question),chunks,clause_parts(question))
        self.assertEqual([e.chunk["chunk_id"] for e in selected],[1,2])
