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
