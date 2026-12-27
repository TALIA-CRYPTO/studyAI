import os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app import database
from app.services import release

class ReleaseTests(unittest.TestCase):
    def test_runtime_lock_is_exact_and_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock=Path(tmp)/'requirements.lock.txt'
            lock.write_text('fastapi==0.0.0\n')
            with self.assertRaises(ValueError):release.verify_runtime_lock(lock)
            lock.write_text('fastapi>=0.0.0\n')
            with self.assertRaises(ValueError):release.verify_runtime_lock(lock)

    def test_production_https_host_and_docs(self):
        with patch.dict(os.environ,{'STUDYAI_PRODUCTION_PREFLIGHT':'1','STUDYAI_ORIGIN':'https://study.example','STUDYAI_INSECURE_HTTP':'0'}):
            with tempfile.TemporaryDirectory() as tmp,patch.object(database,'DB_PATH',str(Path(tmp)/'test.db')):
                database.init_db()
                client=TestClient(app,base_url='https://study.example')
                self.addCleanup(client.close)
                response=client.get('/healthz')
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.json(),{'status':'ok'})
                self.assertIn('max-age=',response.headers['strict-transport-security'])
                self.assertEqual(client.get('/docs').status_code,404)
                self.assertEqual(client.get('/openapi.json').status_code,404)
                self.assertEqual(client.get('/',headers={'Host':'bad.example'}).status_code,400)
                self.assertEqual(client.get('http://study.example/').status_code,400)
                self.assertEqual(client.get('/',headers={'X-Forwarded-Proto':'http'}).status_code,200)

    def test_production_storage_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'STUDYAI_ORIGIN':'https://study.example','STUDYAI_INSECURE_HTTP':'0'}):
            data=Path(tmp)/'data';data.mkdir(mode=0o700)
            other=Path(tmp)/'other';other.mkdir()
            (data/'uploads').symlink_to(other,target_is_directory=True)
            with self.assertRaises(ValueError):release.validate_storage(data)
