"""Bounded PDF extraction in a separate process."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import logging

import pypdf

logger = logging.getLogger(__name__)

PDF_SLOTS=threading.BoundedSemaphore(2)


def parse_pdf(file_bytes):
    if not PDF_SLOTS.acquire(blocking=False):
        raise ValueError("PDF processors busy")
    try:
        # Restrict subprocess environment: no credentials or proxy configuration.
        env={k:v for k,v in os.environ.items() if k in ("PATH","SYSTEMROOT","WINDIR","TEMP","TMP","LANG","LC_ALL")}
        # A hosted runtime may install dependencies in a dedicated target
        # directory only visible to the parent. Use the trusted loaded package
        # path, not inherited PYTHONPATH or any request-controlled path.
        root=Path(__file__).resolve().parents[2]
        package_root=Path(pypdf.__file__).resolve().parent.parent
        bootstrap=("import sys, runpy; sys.path[:0] = sys.argv[1:3]; "
                   "runpy.run_module('app.services.pdf_worker', run_name='__main__')")
        result=subprocess.run([sys.executable,"-I","-c",bootstrap,str(root),str(package_root)],
                              input=file_bytes,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              timeout=15,env=env,cwd=root,
                              check=False)
        if result.returncode!=0:
            logger.warning("PDF worker failed (exit=%d)",result.returncode)
            raise ValueError("Unable to process PDF")
        if len(result.stdout)>13*1024*1024:
            raise ValueError("Unable to process PDF")
        pages=json.loads(result.stdout)
        if not isinstance(pages,list) or not pages:
            raise ValueError("Empty PDF")
        return pages
    except (subprocess.TimeoutExpired,OSError,json.JSONDecodeError):
        raise ValueError("Unable to process PDF") from None
    finally:
        PDF_SLOTS.release()
