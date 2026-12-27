import os,unittest
from unittest.mock import patch
from tests import test_phase4c
from app import database

class DocumentEditTests(unittest.TestCase):
    def setUp(self):
        self.case=test_phase4c.StudyFeatureTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.alice,self.bob=self.case.alice,self.case.bob
        p=patch.dict(os.environ,{'STUDYAI_DOCUMENT_EDITING':'1','STUDYAI_SOURCE_VERIFICATION':'1'})
        p.start();self.addCleanup(p.stop)

    def test_edit_preserves_unchanged_chunks_and_rejects_stale_write(self):
        content='Chlorophyll is a pigment that absorbs light.\n\n'+'Neutral reference sentence. '*30+'\n\nEnd marker is violet.'
        doc=self.case.note(content)
        url=f'/api/documents/{doc}/edit'
        original=self.alice.get(url)
        self.assertEqual(original.status_code,200)
        from app.services.document_processor import DocumentProcessor
        self.assertEqual(original.json()['content'],DocumentProcessor.clean_text(content))
        before=self.alice.get(f'/api/documents/{doc}').json()['chunks']
        change=self.alice.patch(url,json={'revision':0,'title':'Updated','content':content.replace('End marker is violet.','End marker is amber.')})
        self.assertEqual(change.status_code,200,change.text)
        self.assertEqual(change.json()['revision'],1)
        after=self.alice.get(f'/api/documents/{doc}').json()['chunks']
        self.assertEqual(before[0]['id'],after[0]['id'])
        self.assertNotEqual(before[-1]['id'],after[-1]['id'])
        self.assertEqual(self.alice.patch(url,json={'revision':0,'title':'Stale'}).status_code,409)
        self.assertEqual(self.bob.get(url).status_code,404)
        self.assertEqual(self.bob.patch(url,json={'revision':1,'title':'Foreign'}).status_code,404)

    def test_edit_invalidates_citation_and_retains_valid_cards(self):
        doc=self.case.note('Chlorophyll is a pigment that absorbs light. Stomata are pores for gas exchange.')
        asked=self.case.ask()
        card_url=f'/api/reviews/documents/{doc}'
        self.assertEqual(self.alice.post(card_url).status_code,200)
        cards=self.case.due()
        retained=next(x for x in cards if 'Stomata' in x['question'])
        self.assertEqual(self.alice.post(f"/api/reviews/cards/{retained['id']}/grade",json={'rating':'good','revision':0}).status_code,200)
        r=self.alice.patch(f'/api/documents/{doc}/edit',json={'revision':0,'content':'Chlorophyll is a different synthetic pigment. Stomata are pores for gas exchange.'})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(self.alice.get(f"/api/reviews/cards/{retained['id']}").json()['revision'],1)
        self.assertEqual(self.alice.get('/api/reviews/overview').json()['total'],1)
        self.assertFalse(self.alice.get('/api/questions').json()[0]['sources'])
        self.assertEqual(self.alice.get(f"/api/questions/{asked['id']}/sources/{asked['sources'][0]['chunk_id']}").status_code,404)

    def test_duplicate_invalid_and_flag_off(self):
        doc=self.case.note('Example is initial content.')
        self.case.note('Example is other content.')
        url=f'/api/documents/{doc}/edit'
        self.assertEqual(self.alice.patch(url,json={'revision':0,'content':'Example is other content.'}).status_code,409)
        self.assertEqual(self.alice.patch(url,json={'revision':0,'content':'   '}).status_code,400)
        self.assertEqual(self.alice.patch(url,json={'revision':0,'user_id':2}).status_code,422)
        self.assertEqual(self.alice.patch(url,json={'revision':0,'title':'New'},headers={'X-StudyAI-Request':''}).status_code,403)
        with patch.dict(os.environ,{'STUDYAI_DOCUMENT_EDITING':'0'}):
            self.assertEqual(self.alice.get(url).status_code,404)

    def test_uploaded_replacement_is_scoped_atomic_and_validated(self):
        import tempfile
        from pathlib import Path
        from app.routes import documents
        with tempfile.TemporaryDirectory() as upload_dir,patch.object(documents,'UPLOADS_DIR',upload_dir):
            first=self.alice.post('/api/documents/upload',files={'file':('original.txt',b'Chlorophyll is an original synthetic pigment.','text/plain')})
            self.assertEqual(first.status_code,201)
            doc=first.json()['id']
            original_files=set(Path(upload_dir).iterdir())
            url=f'/api/documents/{doc}/replace'
            data={'revision':'0'}
            replacement={'file':('replacement.txt',b'Chlorophyll is a replacement synthetic pigment.','text/plain')}
            self.assertEqual(self.bob.post(url,data=data,files=replacement).status_code,404)
            self.assertEqual(self.alice.post(url,data=data,files={'file':('../bad.txt',b'Invalid','text/plain')}).status_code,400)
            self.assertEqual(set(Path(upload_dir).iterdir()),original_files)
            answer=self.case.ask()
            r=self.alice.post(url,data=data,files=replacement)
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()['revision'],1)
            self.assertEqual(self.alice.post(url,data=data,files=replacement).status_code,409)
            self.assertEqual(len(list(Path(upload_dir).iterdir())),1)
            self.assertFalse(any(p.exists() for p in original_files))
            self.assertIn('replacement synthetic pigment',self.alice.get(f'/api/documents/{doc}').json()['chunks'][0]['content'])
            self.assertFalse(self.alice.get('/api/questions').json()[0]['sources'])

    def test_concurrent_edit_commits_once_and_metadata_only_reuses_index(self):
        from concurrent.futures import ThreadPoolExecutor
        from app.services.embeddings import EmbeddingService
        doc=self.case.note()
        url=f'/api/documents/{doc}/edit'
        old=self.alice.get(f'/api/documents/{doc}').json()['chunks']
        def change(i):
            return self.alice.patch(url,json={'revision':0,'title':f'Updated {i}'})
        with patch.object(EmbeddingService,'get_local_embedding',side_effect=AssertionError('Metadata should not embed')),ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(change,range(2)))
        self.assertEqual(sorted(r.status_code for r in results),[200,409])
        self.assertEqual(self.alice.get(url).json()['revision'],1)
        self.assertEqual(self.alice.get(f'/api/documents/{doc}').json()['chunks'],old)


    def test_answer_commit_revalidates_concurrent_metadata_change(self):
        from app.services.ai import AIService
        doc=self.case.note()
        original=AIService.answer_question
        async def rename(*args,**kwargs):
            result=await original(*args,**kwargs)
            with database.get_db() as conn:
                conn.execute("UPDATE documents SET title='Renamed during request', revision=revision+1 WHERE id=?",(doc,))
            return result
        with patch.object(AIService,'answer_question',side_effect=rename):
            answer=self.case.ask()
        self.assertEqual(answer['sources'][0]['document_title'],'Renamed during request')


class DocumentRevisionMigrationTests(unittest.TestCase):
    def test_pre4d_document_schema_preserved(self):
        import sqlite3,tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp,patch.object(database,'DB_PATH',str(Path(tmp)/'old.db')):
            with sqlite3.connect(database.DB_PATH) as conn:
                conn.execute("""CREATE TABLE documents(id INTEGER PRIMARY KEY AUTOINCREMENT,user_id INTEGER DEFAULT 1,
                 title TEXT NOT NULL,filename TEXT,file_type TEXT NOT NULL,category TEXT DEFAULT 'General',tags TEXT DEFAULT '',
                 file_path TEXT,char_count INTEGER DEFAULT 0,word_count INTEGER DEFAULT 0,content_hash TEXT,created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
                conn.execute("INSERT INTO documents(id,user_id,title,file_type) VALUES(5,7,'Synthetic legacy','note')")
                prior=conn.execute('SELECT * FROM documents').fetchone()
            for _ in range(2):database.init_db()
            with sqlite3.connect(database.DB_PATH) as conn:
                self.assertEqual(conn.execute('SELECT * FROM documents').fetchone(),prior+(0,))
