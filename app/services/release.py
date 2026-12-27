"""Fail-closed production startup checks. Never report secrets or user data."""
import importlib.metadata
import os
import re
import stat
import sys
from pathlib import Path
from app.services.operations import preflight

ROOT=Path(__file__).resolve().parents[2]
LOCK=ROOT/"requirements.lock.txt"


def verify_runtime_lock(path=LOCK):
    if sys.version_info[:2]!=(3,12):
        raise ValueError("Production requires Python 3.12")
    packages={}
    for line in Path(path).read_text().splitlines():
        line=line.strip()
        if not line or line.startswith("#"):continue
        match=re.fullmatch(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+!-]+)",line)
        if not match:raise ValueError("Runtime lock must use exact pins")
        name,version=match.groups()
        canonical=re.sub(r"[-_.]+","-",name).lower()
        if canonical in packages:raise ValueError("Duplicate runtime pin")
        packages[canonical]=version
        try:actual=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            raise ValueError("Missing pinned runtime dependency: "+canonical) from None
        if actual!=version:raise ValueError("Runtime dependency mismatch: "+canonical)
    if not packages:raise ValueError("Empty runtime lock")
    return len(packages)


def validate_storage(data_dir):
    root=Path(data_dir)
    preflight(root)
    uploads=root/"uploads"
    if uploads.is_symlink() or not uploads.is_dir():
        raise ValueError("Private upload directory required")
    if os.name=="posix" and stat.S_IMODE(uploads.stat().st_mode)&0o077:
        raise ValueError("Upload directory must be private")
    for suffix in ("","-wal","-shm","-journal"):
        path=root/("studyai.db"+suffix)
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Unsafe database path")
    return True
