"""Host adapter tests: actual pinned local libSQL engine, mocked private Blob service."""
import importlib.util
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import database
from app.main import app
from app.services import cloud_config, original_storage, shared_limits
from app.services.turso_db import Connection

HOSTED_ENV = {
    "STUDYAI_DEPLOYMENT":"vercel", "STUDYAI_PRODUCTION_PREFLIGHT":"1",
    "STUDYAI_ORIGIN":"https://study.example", "STUDYAI_INSECURE_HTTP":"0",
    "STUDYAI_ENABLE_CLOUD":"0", "TURSO_DATABASE_URL":"libsql://synthetic.turso.io",
    "TURSO_AUTH_TOKEN":"synthetic-never-used", "BLOB_READ_WRITE_TOKEN":"synthetic-never-used",
    "STUDYAI_RATE_LIMIT_SECRET":"synthetic-test-only-secret-32-bytes",
    "STUDYAI_REGISTRATION_ENABLED":"1", "STUDYAI_DOCUMENT_EDITING":"1",
    "STUDYAI_SOURCE_VERIFICATION":"1", "STUDYAI_MONITORING":"0",
}
HAS_SDK = importlib.util.find_spec("libsql") is not None and importlib.util.find_spec("vercel.blob") is not None if importlib.util.find_spec("vercel") else False


class HostedConfigTests(unittest.TestCase):
    def test_vercel_requires_explicit_durable_mode_even_if_lifespan_is_skipped(self):
        with patch.dict(os.environ, {"VERCEL":"1"}, clear=True):
            with self.assertRaises(ValueError):
                with TestClient(app,base_url="https://study.example"):
                    pass

    def test_missing_cloud_credentials_and_invalid_database_are_rejected(self):
        with patch.dict(os.environ, HOSTED_ENV,clear=True):
            cloud_config.validate()
            self.assertEqual(cloud_config.max_upload_bytes(),4_000_000)
            with patch.dict(os.environ,{"TURSO_AUTH_TOKEN":""}):
                with self.assertRaises(ValueError):cloud_config.validate()
            with patch.dict(os.environ,{"TURSO_DATABASE_URL":"libsql://localhost"}):
                with self.assertRaises(ValueError):cloud_config.validate()
        with patch.dict(os.environ,{"VERCEL":"1"},clear=True):
            client=TestClient(app,base_url="https://study.example")
            self.addCleanup(client.close)
            self.assertEqual(client.get("/").status_code,503)
            with self.assertRaises(ValueError):cloud_config.validate()


@unittest.skipUnless(HAS_SDK,"Hosted SDKs not installed; run the hosted release gate")
class HostedAdapterTests(unittest.TestCase):
    def setUp(self):
        import libsql
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        path=str(Path(self.temp.name)/"remote-engine-fixture.db")
        self.env=patch.dict(os.environ,HOSTED_ENV,clear=True)
        self.env.start(); self.addCleanup(self.env.stop)
        def open_local_engine():
            raw=libsql.connect(path,timeout=3.0)
            conn=Connection(raw)
            conn.execute("PRAGMA foreign_keys=ON")
            return conn
        self.connpatch=patch("app.services.turso_db.connect",side_effect=open_local_engine)
        self.connpatch.start();self.addCleanup(self.connpatch.stop)
        database.init_db()
        self.put=patch("vercel.blob.sync.put_blob")
        self.delete=patch("vercel.blob.sync.delete_blob")
        self.put_mock=self.put.start();self.delete_mock=self.delete.start()
        self.put_mock.side_effect=lambda name,*a,**kw:SimpleNamespace(pathname=name)
        self.addCleanup(self.put.stop);self.addCleanup(self.delete.stop)

    def new_client(self):
        client=TestClient(app,base_url="https://study.example",headers={"X-StudyAI-Request":"1"})
        self.addCleanup(client.close)
        return client

    def login_pair(self):
        a,b=self.new_client(),self.new_client()
        for c,name in ((a,"alice_fixture"),(b,"bob_fixture")):
            self.assertEqual(c.post("/api/auth/register",json={"username":name,"password":"synthetic-passphrase"}).status_code,201)
        return a,b

    def test_db_adapter_has_named_numeric_rows_transactions_and_constraints(self):
        with database.get_db() as conn:
            cursor=conn.execute("INSERT INTO users(username,password_hash) VALUES (?,?)",("fixture","not-real"))
            self.assertGreater(cursor.lastrowid,0)
            self.assertEqual(cursor.rowcount,1)
            row=conn.execute("SELECT username,id FROM users").fetchone()
            self.assertEqual(row[0],row["username"])
            self.assertEqual(dict(row)["username"],"fixture")
        with self.assertRaises(sqlite3.IntegrityError):
            with database.get_db() as conn:
                conn.execute("INSERT INTO users(username,password_hash) VALUES (?,?)",("fixture","not-real"))
        with self.assertRaises(RuntimeError):
            with database.get_db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("INSERT INTO users(username,password_hash) VALUES (?,?)",("rollback_fixture","not-real"))
                raise RuntimeError("rollback")
        with database.get_db() as conn:
            self.assertFalse(conn.execute("SELECT 1 FROM users WHERE username=?",("rollback_fixture",)).fetchone())

    def test_multiuser_persistence_private_blob_and_foreign_delete(self):
        a,b=self.login_pair()
        uploaded=a.post("/api/documents/upload",files={"file":("fixture.txt",b"Photosynthesis converts light energy into chemical energy.","text/plain")})
        self.assertEqual(uploaded.status_code,201)
        doc=uploaded.json()["id"]
        self.assertEqual(self.put_mock.call_args.kwargs["access"],"private")
        self.assertFalse(self.put_mock.call_args.kwargs["allow_overwrite"])
        self.assertEqual(b.get(f"/api/documents/{doc}").status_code,404)
        self.assertEqual(b.delete(f"/api/documents/{doc}").status_code,404)
        self.delete_mock.assert_not_called()
        with database.get_db() as conn:
            ref=conn.execute("SELECT file_path,user_id FROM documents WHERE id=?",(doc,)).fetchone()
            self.assertTrue(original_storage.valid_key(ref["file_path"],ref["user_id"]))
        # New client and fresh database connections retain account/index.
        fresh=self.new_client()
        self.assertEqual(fresh.post("/api/auth/login",json={"username":"alice_fixture","password":"synthetic-passphrase"}).status_code,200)
        found=fresh.get("/api/search",params={"q":"photosynthesis","document_id":doc})
        self.assertTrue(found.json()["results"])
        denied=b.get("/api/search",params={"q":"photosynthesis","document_id":doc})
        self.assertEqual(denied.json()["results"],[])
        result=fresh.post("/api/questions",json={"question":"What does photosynthesis convert?","document_id":doc})
        self.assertEqual(result.status_code,200)
        self.assertTrue(result.json()["sources"])
        self.assertEqual(fresh.delete(f"/api/documents/{doc}").status_code,200)
        self.delete_mock.assert_called_once_with(ref["file_path"].removeprefix("blob:"))
        with database.get_db() as conn:
            self.assertFalse(conn.execute("SELECT 1 FROM document_chunks WHERE document_id=?",(doc,)).fetchone())

    def test_shared_rate_limit_persists_across_connections_and_does_not_store_raw_key(self):
        for _ in range(2):shared_limits.enforce("ip:synthetic",2,60,100)
        with self.assertRaises(HTTPException) as error:shared_limits.enforce("ip:synthetic",2,60,100)
        self.assertEqual(error.exception.status_code,429)
        with database.get_db() as conn:
            record=conn.execute("SELECT key,count FROM request_windows").fetchone()
            self.assertEqual(len(record["key"]),64)
            self.assertEqual(record["count"],2)
            self.assertNotIn("synthetic",record["key"])

    def test_blob_failures_never_delete_ambiguous_commits_and_foreign_keys(self):
        self.assertFalse(original_storage.remove("blob:studyai/2_"+"a"*32+".pdf",1,self.temp.name))
        self.delete_mock.assert_not_called()
        ref=original_storage.save(1,".pdf",b"synthetic",self.temp.name)
        original_storage.discard_uncommitted(ref,1,self.temp.name)
        self.delete_mock.assert_not_called()
        self.put_mock.side_effect=RuntimeError("sensitive provider message")
        with self.assertRaises(OSError) as error:original_storage.save(1,".pdf",b"synthetic",self.temp.name)
        self.assertNotIn("sensitive",str(error.exception))

    def test_duplicate_uploaded_original_is_cleaned_but_uncertain_commit_is_not(self):
        a,_=self.login_pair()
        data={"file":("fixture.txt",b"Unique synthetic material for duplicate testing.","text/plain")}
        first=a.post("/api/documents/upload",files=data)
        self.assertEqual(first.status_code,201)
        second=a.post("/api/documents/upload",files=data)
        self.assertEqual(second.status_code,409)
        self.assertEqual(self.delete_mock.call_count,1)
        self.assertEqual(self.delete_mock.call_args.args[0], self.put_mock.call_args.args[0])
        self.delete_mock.reset_mock()
        ref=original_storage.save(1,".txt",b"synthetic",self.temp.name)
        original_storage.discard_uncommitted(ref,1,self.temp.name)
        self.delete_mock.assert_not_called()

    def test_remote_commit_error_mapped_to_uncertain_without_provider_detail(self):
        with patch("app.services.turso_db.Connection.commit",side_effect=sqlite3.OperationalError("sensitive")):
            with self.assertRaises(database.CommitUncertain) as exc:
                with database.get_db() as conn:
                    conn.execute("BEGIN IMMEDIATE")
            self.assertNotIn("sensitive",str(exc.exception))

    def test_hosted_upload_size_guard_and_closed_registration(self):
        a,b=self.login_pair()
        oversized=a.post("/api/documents/upload",files={"file":("large.txt",b"x"*4_000_001,"text/plain")})
        self.assertEqual(oversized.status_code,400)
        self.put_mock.assert_not_called()
        with patch.dict(os.environ,{"STUDYAI_REGISTRATION_ENABLED":"0"}):
            self.assertEqual(a.get("/api/auth/config").json(),{"registration_enabled":False,"max_upload_bytes":4_000_000})
            self.assertEqual(b.post("/api/auth/register",json={"username":"closed_fixture","password":"synthetic-passphrase"}).status_code,403)
