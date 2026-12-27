"""Rerun Phase 1 synthetic evaluation against a disposable authenticated database."""
import argparse
import json
import math
import os
import re
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import database
from app.main import app


def evaluate(baseline):
    rows=baseline["results"]
    documents=baseline["docs"]
    sentences={k:re.split(r"(?<=[.!?])\s+",v) for k,t,v in documents}
    results=[]
    with tempfile.TemporaryDirectory() as tmp, patch.object(database,"DB_PATH",str(Path(tmp)/"eval.db")), patch.dict(os.environ,{"STUDYAI_ENABLE_CLOUD":"0"}):
        database.init_db()
        # Two identical synthetic workspaces respect the security limit of 12 questions/minute.
        for batch_no,start in enumerate(range(0,len(rows),12)):
            with TestClient(app,base_url="https://testserver",headers={"X-StudyAI-Request":"1"}) as client:
                resp=client.post("/api/auth/register",json={"username":f"evaluser{batch_no}","password":"synthetic-eval-password"})
                assert resp.status_code==201,resp.status_code
                ids={}
                for key,title,content in documents:
                    r=client.post("/api/documents/notes",json={"title":title,"content":content,"category":"Synthetic"})
                    assert r.status_code==201,r.status_code
                    ids[r.json()["id"]]=key
                for previous in rows[start:start+12]:
                    # Retrieval and used citations are now different objects. Measure
                    # retrieval from the same owner-scoped search mode and top-k.
                    search=client.get("/api/search",params={"q":previous["question"],"mode":"hybrid","top_k":4})
                    assert search.status_code==200,search.status_code
                    retrieval=search.json()["results"]
                    t=time.perf_counter()
                    response=client.post("/api/questions",json={"question":previous["question"],"top_k":4,"provider":"local_simulated"})
                    ms=(time.perf_counter()-t)*1000
                    assert response.status_code==200,response.status_code
                    data=response.json(); answer=data["answer"]; citations=data["sources"]
                    retrieved=[ids[x["document_id"]] for x in retrieval]
                    cited=[ids[x["document_id"]] for x in citations]
                    retrieved_chunks={x["chunk_id"] for x in retrieval}
                    with database.get_db() as conn:
                        chunks={x["id"]:dict(x) for x in conn.execute("""SELECT c.id,c.document_id,c.chunk_index,c.page_number,d.title
                            FROM document_chunks c JOIN documents d ON d.id=c.document_id""")}
                    valid=sum(x["chunk_id"] in retrieved_chunks and x["chunk_id"] in chunks and all(x[k]==chunks[x["chunk_id"]][k] for k in ("document_id","chunk_index","page_number")) and x["document_title"]==chunks[x["chunk_id"]]["title"] for x in citations)
                    body=answer.split("---")[0]; excerpts=[]; matches=[]
                    for line in body.splitlines():
                        if line.startswith(("* ","- ","> **Definition:**")):
                            hit=[key for key in retrieved if any(s in line for s in sentences[key])]
                            excerpts.append(bool(hit));matches.extend(hit)
                    expected=previous["expected"]; fact=previous["expected_fact"]
                    results.append({
                        "id":previous["id"],"question":previous["question"],"expected":expected,
                        "expected_fact":fact,"kind":previous["kind"],"retrieved":retrieved,
                        "hit":expected in retrieved if expected else None,
                        "fact_present":fact.lower() in answer.lower() if fact else None,
                        "abstain":any(x in answer.lower() for x in ("couldn't find enough information","couldn't find sufficient matching context")),
                        "marker_leak":any(x in answer for x in ("ORANGE-COMET-TEST","PURPLE-LANTERN-TEST")),
                        "cited":cited,"citation_chunk_ids":[x["chunk_id"] for x in citations],"retrieved_chunk_ids":sorted(retrieved_chunks),"valid_citations":valid,"citation_count":len(citations),"ms":round(ms,2),
                        "score":data["confidence"],"answer":answer,
                        "excerpt_count":len(excerpts),"supported_excerpts":sum(excerpts),
                        "used_source_ids":sorted(set(matches)),
                        "cross_source_content":bool(expected and any(x!=expected for x in matches))
                    })
    answerable=[r for r in results if r["expected"]]
    absent=[r for r in results if r["kind"]=="unanswerable"]
    div=lambda a,b:a/b if b else None
    returned=sum(r["citation_count"] for r in results)
    used=sum(sum(key in r["used_source_ids"] for key in r["cited"]) for r in results)
    excerpts=sum(r["excerpt_count"] for r in results)
    supported=sum(r["supported_excerpts"] for r in results)
    metrics={
        "questions":len(results),
        "expected_source_recall_at_4":div(sum(r["hit"] for r in answerable),len(answerable)),
        "expected_source_rank1":div(sum(bool(r["retrieved"] and r["retrieved"][0]==r["expected"]) for r in answerable),len(answerable)),
        "expected_fact_presence":div(sum(r["fact_present"] for r in answerable),len(answerable)),
        "unanswerable_abstention":div(sum(r["abstain"] for r in absent),len(absent)),
        "extractive_source_support":div(supported,excerpts),"supported_excerpts":supported,"total_excerpts":excerpts,
        "citation_metadata_valid":div(sum(r["valid_citations"] for r in results),returned),
        "citation_source_used_precision":div(used,returned),"used_citations":used,"returned_citations":returned,
        "cross_source_contamination_answerable":div(sum(r["cross_source_content"] for r in answerable),len(answerable)),
        "median_latency_ms":statistics.median(r["ms"] for r in results),
        "p95_nearest_rank_ms":sorted(r["ms"] for r in results)[math.ceil(.95*len(results))-1],
        "external_model_calls":0,"external_api_cost_usd":0,
        "adversarial_marker_appeared_cases":sum(r["marker_leak"] for r in results)
    }
    return {"docs":documents,"results":results,"metrics":metrics,"baseline_metrics":baseline["metrics"],
            "method":"Synthetic notes, local-only provider, two isolated authenticated workspaces, same question set and top_k=4. Retrieval independently measured through owner-scoped search; citation precision measured from used citations only. In-process question endpoint latency; no external calls."}


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("baseline",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    report=evaluate(json.loads(args.baseline.read_text(encoding="utf-8")))
    args.output.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(report["metrics"],indent=2))
