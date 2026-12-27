import os,unittest
from unittest.mock import patch
from tests import test_phase4c

class PersonalizedDashboardTests(unittest.TestCase):
    def setUp(self):
        self.case=test_phase4c.StudyFeatureTests();self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        p=patch.dict(os.environ,{"STUDYAI_PERSONAL_DASHBOARD":"1"})
        p.start();self.addCleanup(p.stop)
        self.alice,self.bob=self.case.alice,self.case.bob

    def test_dashboard_private_snapshot_and_recommendation(self):
        doc=self.case.note()
        q=self.case.ask()
        self.alice.put(f"/api/questions/{q['id']}/feedback",json={"rating":"incorrect"})
        self.case.create_review_deck(doc)
        result=self.alice.get('/api/stats').json()['study_dashboard']
        self.assertEqual(result['reviews']['due'],1)
        self.assertEqual(result['feedback_counts']['incorrect'],1)
        self.assertEqual(result['recent_feedback'][0]['question_id'],q['id'])
        self.assertEqual(result['recommended_action'],'review_due')
        foreign=self.bob.get('/api/stats').json()['study_dashboard']
        self.assertEqual(foreign['reviews']['due'],0)
        self.assertEqual(foreign['recent_feedback'],[])
        self.assertEqual(foreign['recommended_action'],'add_document')
        card=self.case.due()[0]
        self.alice.post(f"/api/reviews/cards/{card['id']}/grade",json={"rating":"hard","revision":0})
        result=self.alice.get('/api/stats').json()['study_dashboard']
        self.assertEqual(result['reviews']['reviewed_today'],1)
        self.assertEqual(result['recent_reviews'][0]['id'],card['id'])
        self.assertEqual(result['recommended_action'],'practice_subject')

    def test_dashboard_flags_and_deleted_records(self):
        doc=self.case.note();q=self.case.ask();self.case.create_review_deck(doc)
        self.alice.put(f"/api/questions/{q['id']}/feedback",json={"rating":"helpful"})
        self.alice.delete(f"/api/questions/{q['id']}")
        self.alice.delete(f"/api/documents/{doc}")
        result=self.alice.get('/api/stats').json()['study_dashboard']
        self.assertEqual(result['reviews']['total'],0)
        self.assertEqual(sum(result['feedback_counts'].values()),0)
        with patch.dict(os.environ,{"STUDYAI_SPACED_REPETITION":"0","STUDYAI_ANSWER_FEEDBACK":"0"}):
            result=self.alice.get('/api/stats').json()['study_dashboard']
            self.assertIsNone(result['reviews'])
            self.assertIsNone(result['feedback_counts'])
        with patch.dict(os.environ,{"STUDYAI_PERSONAL_DASHBOARD":"0"}):
            self.assertIsNone(self.alice.get('/api/stats').json()['study_dashboard'])
