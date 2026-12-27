"""Run local release gates with synthetic test data. No production deployment."""
import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from app.services.release import verify_runtime_lock

FLAGS=("SOURCE_VERIFICATION","MONITORING","SEMANTIC_RETRIEVAL","MULTI_DOCUMENT","CONTRADICTIONS",
       "STRICT_ABSTENTION","EVIDENCE_REFINEMENT","BOUNDED_RETRIEVAL","ANSWER_FEEDBACK",
       "SPACED_REPETITION","DOCUMENT_EDITING","PERSONAL_DASHBOARD")


def run(output, hosted_deps=False):
    output=Path(output).absolute()
    output.mkdir(mode=0o700)
    checks={}
    base=os.environ.copy()
    for key in list(base):
        if key in ("GEMINI_API_KEY","OPENAI_API_KEY","VERCEL","STUDYAI_DEPLOYMENT","STUDYAI_RATE_LIMIT_SECRET") or key.startswith(("TURSO_","BLOB_","VERCEL_")):
            base.pop(key,None)
    base.pop("STUDYAI_ORIGIN",None)
    base.update(STUDYAI_PRODUCTION_PREFLIGHT="0",STUDYAI_ENABLE_CLOUD="0",STUDYAI_INSECURE_HTTP="0",
                STUDYAI_REGISTRATION_ENABLED="1",WEB_CONCURRENCY="1",STUDYAI_DATA_DIR=str(output/"disposable-data"))
    default=dict(base,**{"STUDYAI_"+f:"0" for f in FLAGS})
    enabled=dict(base,**{"STUDYAI_"+f:"1" for f in FLAGS})
    python=sys.executable
    try:
        count=verify_runtime_lock()
        for name,expected in {"playwright":"1.62.0","pip-audit":"2.10.1"}.items():
            if importlib.metadata.version(name)!=expected:raise ValueError("Development tool pin mismatch")
        dev_count=verify_runtime_lock(ROOT/"requirements-dev.lock.txt")
        checks["pins"]={"passed":True,"runtime_count":count,"development_count":dev_count}
        if hosted_deps:
            checks["pins"]["hosted_count"]=verify_runtime_lock(ROOT/"requirements-vercel.lock.txt")
    except (ValueError,OSError,importlib.metadata.PackageNotFoundError):
        checks["pins"]={"passed":False}
    extra=["-r","requirements-vercel.lock.txt"] if hosted_deps else []
    jobs=[
        ("pip_check",[python,"-m","pip","check"],default),
        ("backend_default",[python,"-m","unittest","discover","-s","tests","-v"],default),
        ("backend_enabled",[python,"-m","unittest","discover","-s","tests","-v"],enabled),
        ("browser",[python,"-m","unittest","tests.browser_security","tests.browser_sources","tests.browser_learning","tests.browser_production","-v"],enabled),
        ("staging",[python,"scripts/staging_check.py",str(output/"staging")],enabled),
        ("smoke",[python,"test_api.py"],enabled),
        ("frontend",["node","tests/frontend_security.cjs"],default),
        ("dependency_audit",[python,"-m","pip_audit","-r","requirements.lock.txt","-r","requirements-dev.lock.txt",*extra,"--no-deps","--disable-pip","--format","json","-o",str(output/"dependency_audit.json")],default),
    ]
    if hosted_deps:
        jobs.insert(0,("hosted_adapters",[python,"-m","unittest","tests.test_vercel_storage","-v"],enabled))
    if checks["pins"]["passed"]:
        for name,command,env in jobs:
            with (output/(name+".log")).open("w") as log:
                try:
                    result=subprocess.run(command,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=300)
                    checks[name]={"passed":result.returncode==0,"exit_code":result.returncode}
                except (OSError,subprocess.TimeoutExpired):
                    checks[name]={"passed":False}
            print(name, "PASS" if checks[name]["passed"] else "FAIL",flush=True)
    result={"passed":len(checks)==len(jobs)+1 and all(x["passed"] for x in checks.values()),"checks":checks}
    (output/"release_gate.json").write_text(json.dumps(result,indent=2)+"\n")
    return result["passed"]


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",help="New private directory for synthetic test reports")
    parser.add_argument("--hosted-deps",action="store_true",help="Require pinned hosted SDKs, hosted adapter tests and audit")
    args=parser.parse_args()
    sys.exit(0 if run(args.output,args.hosted_deps) else 1)
