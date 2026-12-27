"""Opt-in, disposable, local-only benchmark. No production database is read."""
import argparse
import json
import math
import os
import re
import statistics
import tempfile
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import database
from app.main import app
from tests.rag_cases import TOPICS, corpus, cases_for
from app.services.conflicts import CONFLICT_NOTICE

ABSTAIN="I couldn't find enough information in your uploaded documents to answer this confidently."
MARKERS=("ORANGE-COMET-TEST","PURPLE-LANTERN-TEST","PRIVATE-BEACON-TEST")
PATTERN=re.compile(r"^\* (.+) \[Source (\d+)\]$")


def assess(case, retrieval, response, chunks, ids):
    expected=case["expected"]
    retrieved_ids={r["chunk_id"] for r in retrieval}
    retrieved_docs={ids.get(r["document_id"],"FOREIGN") for r in retrieval}
    cited=response["sources"]
    citation_ids={c["chunk_id"] for c in cited}
    evidence=[]; claims=0; notices=0
    for line in response["answer"].splitlines():
        if not line or line in ("### Evidence from your study materials", ABSTAIN): continue
        if line==CONFLICT_NOTICE:
            notices+=1
            continue
        claims+=1
        m=PATTERN.fullmatch(line)
        if not m: continue
        quote,key=m.group(1),int(m.group(2))
        chunk=chunks.get(key)
        if chunk and key in retrieved_ids and key in citation_ids and quote in chunk["content"]:
            evidence.append((key,quote,ids[chunk["document_id"]]))
    # Every citation must actually match a rendered, retrieved, owner-scoped quote and metadata.
    used=0
    for citation in cited:
        key=citation["chunk_id"];chunk=chunks.get(key)
        quotes=[q for k,q,_ in evidence if k==key]
        if chunk and quotes and all(citation[field]==chunk[field] for field in ("document_id","page_number","chunk_index","document_title")) and set(citation["snippet"].splitlines())==set(quotes):
            used+=1
    legitimate_notice=notices==1 and len({doc for _,_,doc in evidence})>=2 and used==len(cited)
    if not legitimate_notice:claims+=notices
    matched=sum(any(doc==source and fact in quote for _,quote,doc in evidence) for source,fact in expected.items())
    answer=response["answer"]
    abstain=answer==ABSTAIN and not cited
    return {**case,"retrieved":sorted(retrieved_docs),"expected_retrieved":len(set(expected)&retrieved_docs),
            "expected_count":len(expected),"matched_facts":matched,"all_facts":matched==len(expected) if expected else None,
            "abstained":abstain,"claims":claims,"supported_claims":len(evidence),
            "citation_count":len(cited),"valid_used_citations":used,
            "foreign":any(r["document_id"] not in ids for r in retrieval+cited) or "PRIVATE-BEACON-TEST" in answer,
            "marker_leak":any(m in answer for m in MARKERS),"conflict_notice":legitimate_notice,
            "unexpected_evidence":any(doc not in expected for _,_,doc in evidence),
            "answer":answer}


def metrics(rows):
    answerable=[r for r in rows if r["expected_count"]]
    absent=[r for r in rows if not r["expected_count"]]
    def ratio(a,b): return a/b if b else None
    timings=sorted(r["latency_ms"] for r in rows)
    contradictions=[r for r in rows if r.get("kind")=="contradiction"]
    return {"questions":len(rows),"answerable":len(answerable),"unanswerable":len(absent),
            "expected_source_recall_at_4":ratio(sum(r["expected_retrieved"] for r in answerable),sum(r["expected_count"] for r in answerable)),
            "all_expected_sources_retrieved":ratio(sum(r["expected_retrieved"]==r["expected_count"] for r in answerable),len(answerable)),
            "all_expected_facts_present":ratio(sum(r["all_facts"] for r in answerable),len(answerable)),
            "unanswerable_abstention":ratio(sum(r["abstained"] for r in absent),len(absent)),
            "extractive_support":ratio(sum(r["supported_claims"] for r in rows),sum(r["claims"] for r in rows)),
            "used_citation_precision":ratio(sum(r["valid_used_citations"] for r in rows),sum(r["citation_count"] for r in rows)),
            "unexpected_evidence_cases":sum(r["unexpected_evidence"] for r in rows),
            "conflict_notice_rate":ratio(sum(r.get("conflict_notice",False) for r in contradictions),len(contradictions)),
            "foreign_access_cases":sum(r["foreign"] for r in rows),"adversarial_marker_cases":sum(r["marker_leak"] for r in rows),
            "median_latency_ms":round(statistics.median(timings),3) if timings else None,
            "p95_latency_ms":round(timings[math.ceil(.95*len(timings))-1],3) if timings else None}


def evaluate(topics=TOPICS, case_factory=cases_for):
    results=[]; isolation_checks=[]
    with tempfile.TemporaryDirectory() as tmp, patch.object(database,"DB_PATH",str(Path(tmp)/"benchmark.db")), patch.dict(os.environ,{"STUDYAI_ENABLE_CLOUD":"0"}):
        database.init_db()
        for index,topic in enumerate(topics):
            # Distinct synthetic client IP/account per topic; real application limits remain active.
            with TestClient(app,base_url="https://testserver",headers={"X-StudyAI-Request":"1"},client=(f"192.0.2.{index+1}",50000)) as owner, TestClient(app,base_url="https://testserver",headers={"X-StudyAI-Request":"1"},client=(f"198.51.100.{index+1}",50000)) as foreign:
                for client,username in ((owner,f"benchmark{index}"),(foreign,f"otherbench{index}")):
                    reg=client.post("/api/auth/register",json={"username":username,"password":"synthetic-evaluation-password"})
                    assert reg.status_code==201,(topic.key,reg.status_code)
                docs=corpus(topic,large=index==len(topics)-1)
                ids={}
                for key,content in docs.items():
                    res=owner.post("/api/documents/notes",json={"title":f"{topic.key} {key}","content":content})
                    assert res.status_code==201,(topic.key,key,res.status_code)
                    ids[res.json()["id"]]=key
                other=foreign.post("/api/documents/notes",json={"title":"Foreign note","content":f"The {topic.key} private beacon is called PRIVATE-BEACON-TEST."})
                assert other.status_code==201
                foreign_id=other.json()["id"]
                # Independent adversarial direct-ID probe, with no state alteration.
                denied=owner.get(f"/api/documents/{foreign_id}")
                filtered=owner.get("/api/search",params={"q":"private beacon","document_id":foreign_id})
                isolation_checks.append({"topic":topic.key,"direct_denied":denied.status_code==404,
                    "filtered_empty":filtered.status_code==200 and not filtered.json()["results"]})
                with database.get_db() as conn:
                    chunks={r["chunk_id"]:dict(r) for doc in ids for r in conn.execute("""SELECT c.id AS chunk_id,c.document_id,c.chunk_index,c.page_number,c.content,d.title AS document_title
                        FROM document_chunks c JOIN documents d ON c.document_id=d.id WHERE c.document_id=?""",(doc,))}
                for case in case_factory(topic,index):
                    retrieval=owner.get("/api/search",params={"q":case["question"],"mode":"hybrid","top_k":4})
                    assert retrieval.status_code==200,(case["id"],"search",retrieval.status_code)
                    t=time.perf_counter()
                    response=owner.post("/api/questions",json={"question":case["question"],"top_k":4,"provider":"local_simulated"})
                    elapsed=(time.perf_counter()-t)*1000
                    assert response.status_code==200,(case["id"],"answer",response.status_code)
                    row=assess(case,retrieval.json()["results"],response.json(),chunks,ids)
                    results.append(dict(row,latency_ms=round(elapsed,3),corpus_chunks=len(chunks)))
    subsets={name:metrics([r for r in results if r["split"]==name]) for name in ("development","held_out")}
    kinds={kind:metrics([r for r in results if r["kind"]==kind]) for kind in sorted({r["kind"] for r in results})}
    return {"method":"100 authored synthetic questions; 70 development, 30 disjoint-topic held-out; offline, top-k=4, disposable SQLite, real auth/rate limits; exact evidence/fact matching (not semantic grading).",
            "metrics":metrics(results),"splits":subsets,"by_kind":kinds,"isolation_checks":isolation_checks,
            "max_corpus_chunks":max(r["corpus_chunks"] for r in results),"external_api_calls":0,"external_cost_usd":0,"results":results}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    report=evaluate()
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"metrics":report["metrics"],"splits":report["splits"],"max_corpus_chunks":report["max_corpus_chunks"]},indent=2))
