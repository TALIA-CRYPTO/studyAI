import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app import database
from app.services import operations

class OperationsTests(unittest.TestCase):
    def test_backup_restore_and_reject_existing_or_corrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); src=root/'data'; src.mkdir(); (src/'uploads').mkdir()
            with patch.object(database,'DB_PATH',str(src/'studyai.db')):
                database.init_db()
                upload=src/'uploads'/'synthetic.txt'; upload.write_text('Synthetic text.')
                with database.get_db() as c:
                    c.execute("INSERT INTO users VALUES (1,'synthetic','synthetic-placeholder')")
                    c.execute("INSERT INTO documents(id,user_id,title,file_type,file_path) VALUES(1,1,'Synthetic','txt',?)",(str(upload),))
                    c.execute("INSERT INTO sessions VALUES('synthetic-hash',1,12345)")
                    c.execute("INSERT INTO document_chunks(id,document_id,chunk_index,content) VALUES(1,1,0,'Synthetic text.')")
                    c.execute("INSERT INTO questions(id,user_id,question,answer) VALUES(1,1,'Synthetic?','Synthetic.')")
                    c.execute("INSERT INTO answer_feedback VALUES(1,'helpful',1)")
                    c.execute("INSERT INTO review_cards(chunk_id,fingerprint,question,answer,due_at) VALUES(1,?,'Synthetic?','Synthetic text.',1)",('a'*64,))
                backup=root/'backup'; restore=root/'restore'
                operations.backup(src,backup)
                operations.restore(backup,restore)
                with sqlite3.connect(restore/'studyai.db') as c:
                    for table in ('users','documents','document_chunks','questions','answer_feedback','review_cards'):
                        self.assertEqual(c.execute('SELECT count(*) FROM '+table).fetchone()[0],1)
                    self.assertEqual(c.execute('SELECT count(*) FROM sessions').fetchone()[0],0)
                    self.assertEqual(Path(c.execute('SELECT file_path FROM documents').fetchone()[0]),restore/'uploads'/'synthetic.txt')
                self.assertEqual((restore/'uploads'/'synthetic.txt').read_text(),'Synthetic text.')
                with self.assertRaises(ValueError): operations.restore(backup,restore)
                (backup/'uploads'/'synthetic.txt').write_text('changed')
                with self.assertRaises(ValueError): operations.restore(backup,root/'bad')
                self.assertFalse((root/'bad').exists())
    def test_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ,{'STUDYAI_ORIGIN':'http://localhost','STUDYAI_INSECURE_HTTP':'1'}):
                with self.assertRaises(ValueError): operations.preflight(Path(tmp))
            with patch.dict(os.environ,{'STUDYAI_ORIGIN':'https://study.example','STUDYAI_INSECURE_HTTP':'0'}):
                self.assertGreater(operations.preflight(Path(tmp))['free_bytes'],0)
    def test_integrity_detects_foreign_key_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'bad.db'
            with sqlite3.connect(path) as c:
                c.executescript('CREATE TABLE parent(id INTEGER PRIMARY KEY); CREATE TABLE child(parent INTEGER REFERENCES parent(id)); INSERT INTO child VALUES(1);')
            with self.assertRaises(ValueError): operations.verify_database(path)

    def test_abrupt_exit_rolls_back_uncommitted_write(self):
        import subprocess,sys
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'crash.db'
            with patch.object(database,'DB_PATH',str(path)):
                database.init_db()
                with database.get_db() as c:
                    c.execute("INSERT INTO questions(question,answer) VALUES('Synthetic committed','Synthetic')")
            subprocess.run([sys.executable,"-c","import sqlite3,os,sys; c=sqlite3.connect(sys.argv[1]); c.execute('BEGIN IMMEDIATE'); c.execute(\"INSERT INTO questions(question,answer) VALUES('Synthetic uncommitted','Synthetic')\"); os._exit(9)",str(path)],check=False)
            operations.verify_database(path)
            with sqlite3.connect(path) as c:
                self.assertEqual(c.execute('SELECT count(*) FROM questions').fetchone()[0],1)

    def test_concurrent_two_account_api_reads_are_isolated(self):
        from concurrent.futures import ThreadPoolExecutor
        from tests.test_phase4c import StudyFeatureTests
        case=StudyFeatureTests()
        case.setUp()
        try:
            case.note('Chlorophyll is an artificial test definition for the first account.')
            case.note('Chlorophyll is a separate synthetic definition for the second account.',client=case.bob)
            def request(i):
                client=case.alice if i%2==0 else case.bob
                answer=case.ask(client)['answer']
                self.assertIn('first account' if i%2==0 else 'second account',answer)
                self.assertNotIn('second account' if i%2==0 else 'first account',answer)
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(request,range(12)))
        finally:
            case.doCleanups()

    def test_private_directory_and_storage_monitor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            status=operations.storage_status(root)
            self.assertGreater(status["free_bytes"],0)
            self.assertGreaterEqual(status["total_bytes"],status["free_bytes"])
            if os.name=="posix":
                root.chmod(0o755)
                with patch.dict(os.environ,{"STUDYAI_ORIGIN":"https://study.example","STUDYAI_INSECURE_HTTP":"0"}):
                    with self.assertRaises(ValueError):operations.preflight(root)
