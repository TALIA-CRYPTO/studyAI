"""Bounded PDF extraction in a separate process."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

PDF_SLOTS=threading.BoundedSemaphore(2)


def parse_pdf(file_bytes):
    if not PDF_SLOTS.acquire(blocking=False):
        raise ValueError("PDF processors busy")
    try:
        # Restrict subprocess environment: no credentials or proxy configuration.
        env={k:v for k,v in os.environ.items() if k in ("PATH","SYSTEMROOT","WINDIR","TEMP","TMP","LANG","LC_ALL")}
        result=subprocess.run([sys.executable,"-m","app.services.pdf_worker"],
                              input=file_bytes,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              timeout=15,env=env,cwd=Path(__file__).resolve().parents[2],
                              check=False)
        if result.returncode!=0 or len(result.stdout)>13*1024*1024:
            raise ValueError("Unable to process PDF")
        pages=json.loads(result.stdout)
        if not isinstance(pages,list) or not pages:
            raise ValueError("Empty PDF")
        return pages
    except (subprocess.TimeoutExpired,OSError,json.JSONDecodeError):
        raise ValueError("Unable to process PDF") from None
    finally:
        PDF_SLOTS.release()
