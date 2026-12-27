"""Isolated smoke test; never writes to a running application or real database."""
import tempfile
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import database
from app.main import app


def main():
    with tempfile.TemporaryDirectory() as tmp, patch.object(database,"DB_PATH",str(Path(tmp)/"smoke.db")):
        database.init_db()
        with TestClient(app,base_url="https://testserver",headers={"X-StudyAI-Request":"1"}) as client:
            response=client.post("/api/auth/register",json={"username":"smokeuser","password":"synthetic-smoke-password"})
            assert response.status_code==201
            for title,content in [
                ("Operating Systems","Process scheduling allocates CPU time to runnable processes."),
                ("Object Oriented Programming","Polymorphism allows objects of different classes to respond to the same method call.")
            ]:
                response=client.post("/api/documents/notes",json={"title":title,"content":content})
                assert response.status_code==201
            response=client.get("/api/search?q=process+scheduling&mode=hybrid&top_k=3")
            assert response.status_code==200
            assert any(x["document_title"]=="Operating Systems" for x in response.json()["results"])
            print("Search smoke test: passed")
            response=client.post("/api/questions",json={"question":"What is polymorphism?","provider":"local_simulated"})
            assert response.status_code==200
            data=response.json()
            assert "polymorphism" in data["answer"].lower()
            assert any(x["document_title"]=="Object Oriented Programming" for x in data["sources"])
            print("RAG smoke test: passed")


if __name__=="__main__":
    main()
