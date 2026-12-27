import asyncio,os,sqlite3,unittest
from unittest.mock import patch
from app.services.search import SearchService, BoundedCandidates

class SearchOptimizationTests(unittest.TestCase):
    def test_bounded_candidates_keep_exact_order_and_facets(self):
        rows=[{'chunk_id':i,'score':(i%5)/5,'_clause_scores':[(i%3)/2,(i%7)/6]} for i in range(1,500)]
        bounded=BoundedCandidates(4,2)
        for row in rows:bounded.add(row)
        ranked=sorted(rows,key=lambda x:(-x['score'],x['chunk_id']))
        expected=[];seen=set()
        for facet in range(2):
            best=max((r for r in ranked if r['_clause_scores'][facet]>=.55),key=lambda r:(r['_clause_scores'][facet],r['score'],-r['chunk_id']))
            if best['chunk_id'] not in seen: expected.append(best);seen.add(best['chunk_id'])
        for r in ranked:
            if len(expected)==4:break
            if r['chunk_id'] not in seen:expected.append(r);seen.add(r['chunk_id'])
        self.assertEqual(bounded.select(),expected)
        self.assertLessEqual(len(bounded.heap)+len(bounded.facets),6)

    def test_search_results_identical_and_filtered(self):
        from tests.evaluate_search_scale import fixture
        with fixture(150) as conn,patch.dict(os.environ,{'STUDYAI_SEMANTIC_RETRIEVAL':'1','STUDYAI_MULTI_DOCUMENT':'1'}):
            for query in ('What is the synthetic orbital period?','Give orbital period and angular frequency.','unmatched keyword'):
                for opts in ({},{'category':'Science'},{'document_id':2},{'document_id':3}):
                    with patch.dict(os.environ,{'STUDYAI_BOUNDED_RETRIEVAL':'0'}):
                        old=asyncio.run(SearchService.search_chunks(conn,query,1,top_k=4,**opts))
                    with patch.dict(os.environ,{'STUDYAI_BOUNDED_RETRIEVAL':'1'}):
                        new=asyncio.run(SearchService.search_chunks(conn,query,1,top_k=4,**opts))
                    self.assertEqual(old,new)
                    self.assertTrue(all(r['document_id']!=3 for r in new))
